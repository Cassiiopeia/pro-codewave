"""TypeScript language service > common call graph; sources are copied and only parsed, nothing installed or run"""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from procodewave.core.callgraph import CallGraph, Function, RawCall, link_calls
from procodewave.core.trust import safe_which
from procodewave.engines.joern import _stage
from procodewave.engines.typescript_install import VERSION, ensure_typescript
from procodewave.engines.typescript_project import describe_project
from procodewave.repository_files import SKIP_DIRS

_SCRIPT = Path(__file__).with_name('tsc_calls.js')
_DEFAULT_TIMEOUT_SECONDS = 900
_MAXIMUM_FILE_BYTES = 1_000_000
_NODE_HEAP = '--max-old-space-size=4096'
SUFFIXES = ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx')
_UNSUPPORTED_SUFFIXES = ('.vue', '.svelte', '.astro')


def _not_checked(reason: str) -> Tuple[CallGraph, List[Dict[str, str]]]:
    message = f'calls were not traced (javascript): {reason}'
    return CallGraph(engine=f'typescript {VERSION}', language='javascript', not_checked=[message]), []


def _skipped_files(repo_root: Path) -> List[str]:
    large, unsupported = 0, 0
    for folder, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(folder, d))]
        for name in files:
            path = os.path.join(folder, name)
            if name.endswith(SUFFIXES) and not os.path.islink(path) and os.path.getsize(path) > _MAXIMUM_FILE_BYTES:
                large += 1
            unsupported += name.endswith(_UNSUPPORTED_SUFFIXES)
    notes = []
    if large:
        notes.append(f'{large} source files over {_MAXIMUM_FILE_BYTES} bytes were not traced')
    if unsupported:
        notes.append(f'{unsupported} .vue, .svelte or .astro files were not traced')
    return notes


def load_export(text: str, packages: Dict[str, str], depends: Dict[str, List[str]]
                ) -> Tuple[CallGraph, List[Dict[str, str]]]:
    """JSON lines of tsc_calls.js > (call graph, entry point and rule facts for the language adapter)"""
    functions: Dict[str, Function] = {}
    raw_calls: List[RawCall] = []
    parents: Dict[str, List[str]] = {}
    entries: List[Dict[str, str]] = []
    notes: List[str] = []
    folders = sorted(packages, key=len, reverse=True)
    # only '\n' ends a record: JSON.stringify leaves U+2028 and U+2029 inside strings
    for line in filter(None, text.split('\n')):
        record: Dict[str, Any] = json.loads(line)
        kind = record.pop('record')
        if kind == 'function':
            unit = next((packages[f] for f in folders if record['file'].startswith(f + '/')), '')
            functions[record['id']] = Function(unit=unit, **record)
        elif kind == 'call':
            raw_calls.append(RawCall(**record))
        elif kind == 'parent':
            parents.setdefault(record['child'], []).append(record['parent'])
        elif kind in ('entry', 'fact'):
            entries.append({'record': kind, **record})
        elif kind == 'note':
            notes.append(record['text'])
    calls = link_calls(raw_calls, functions, parents, depends)
    graph = CallGraph(engine=f'typescript {VERSION}', language='javascript', functions=functions,
                      calls=calls, not_checked=notes, parents=parents)
    return graph, entries


def export_project(repo_root: Path, timeout: int = _DEFAULT_TIMEOUT_SECONDS
                   ) -> Tuple[CallGraph, List[Dict[str, str]]]:
    """Call graph and entry point facts. A failure is reported in `not_checked`, never replaced by text search"""
    repo_root = Path(repo_root).resolve()
    node = safe_which('node', repo_root)
    if not node:
        return _not_checked('Node.js is not installed')
    compiler, reason = ensure_typescript(repo_root)
    if reason:
        return _not_checked(reason)
    project = describe_project(repo_root)
    with tempfile.TemporaryDirectory(prefix='procodewave-typescript-') as folder:
        work = Path(folder).resolve()
        if not _stage(repo_root, work / 'source', SUFFIXES):
            return _not_checked('no source files')
        request, export = work / 'request.json', work / 'graph.jsonl'
        request.write_text(json.dumps({**project, 'compiler': str(compiler), 'source': str(work / 'source'),
                                       'output': str(export)}), encoding='utf-8')
        # NODE_OPTIONS and NODE_PATH could load other code into the run
        environment = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
        try:
            done = subprocess.run([node, _NODE_HEAP, str(_SCRIPT), str(request)], cwd=str(work), env=environment,
                                  capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return _not_checked(f'TypeScript exceeded {timeout} seconds')
        except OSError as error:
            return _not_checked(f'Node.js did not start ({type(error).__name__})')
        if done.returncode != 0 or not export.exists():
            return _not_checked(f'TypeScript exited with {done.returncode}')
        graph, entries = load_export(export.read_text(encoding='utf-8'), project['packages'], project['depends'])
    graph.not_checked += project['notes'] + _skipped_files(repo_root)
    return graph, entries


def build_call_graph(repo_root: Path, timeout: int = _DEFAULT_TIMEOUT_SECONDS) -> CallGraph:
    return export_project(repo_root, timeout)[0]
