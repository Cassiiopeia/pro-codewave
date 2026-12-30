"""Joern > common call graph. The repository is only read: regular source files are copied to a temp folder"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from procodewave.core.callgraph import CallGraph, Function, RawCall, link_calls
from procodewave.core.trust import is_from_repository
from procodewave.joern_indexer import resolve_java_home, resolve_joern_bin
from procodewave.joern_install import installed_version
from procodewave.repository_files import SKIP_DIRS

_SCRIPT = Path(__file__).with_name('export_calls.sc')
_DEFAULT_TIMEOUT_SECONDS = 1800
_MAXIMUM_FILE_BYTES = 1_000_000
_DEFAULT_JAVA_OPTIONS = '-Xmx4g'
_LINE_OFFSETS = {'csharp': 1}  # the C# frontend counts lines from 0

# language > (joern-parse frontend, source suffixes)
LANGUAGES = {
    'python': ('PYTHONSRC', ('.py',)),
    'java': ('JAVASRC', ('.java',)),
    'kotlin': ('KOTLIN', ('.kt', '.kts')),
    'c': ('NEWC', ('.c', '.h', '.cpp', '.cc', '.cxx', '.hpp')),
    'javascript': ('JSSRC', ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx')),
    'csharp': ('CSHARPSRC', ('.cs',)),
}


def _stage(repo_root: Path, stage_dir: Path, suffixes: tuple) -> int:
    """Copy source files, keeping relative paths; links are skipped so nothing outside the repository is read"""
    copied = 0
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(root, d))]
        for name in files:
            source = Path(root) / name
            if not name.endswith(suffixes) or source.is_symlink() or source.stat().st_size > _MAXIMUM_FILE_BYTES:
                continue
            target = stage_dir / source.relative_to(repo_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            copied += 1
    return copied


def _engine_name() -> str:
    joern = resolve_joern_bin()
    return f'joern {installed_version(joern.parent)}' if joern else 'joern'


def load_export(text: str, language: str) -> CallGraph:
    """Records of export_calls.sc > call graph"""
    functions: Dict[str, Function] = {}
    raw_calls: List[RawCall] = []
    parents: Dict[str, List[str]] = {}
    offset = _LINE_OFFSETS.get(language, 0)
    for record in text.splitlines():
        kind, *fields = record.split('\t')
        if kind == 'F':
            identifier, name, file, line, end_line, owner = fields
            functions[identifier] = Function(identifier, name, file.replace('\\', '/'), int(line) + offset, int(end_line) + offset, owner)
        elif kind == 'C':
            caller, name, file, line, receiver, *candidates = fields
            raw_calls.append(RawCall(caller, name, file.replace('\\', '/'), int(line) + offset, candidates,
                                     None if receiver == '-' else receiver))
        elif kind == 'P':
            parents.setdefault(fields[0], []).append(fields[1])
    return CallGraph(engine=_engine_name(), language=language, functions=functions,
                     calls=link_calls(raw_calls, functions, parents))


def _not_checked(language: str, reason: str) -> CallGraph:
    return CallGraph(engine=_engine_name(), language=language,
                     not_checked=[f'calls were not traced ({language}): {reason}'])


def _run(command: List[str], cwd: Path, timeout: int, variables: Optional[dict] = None) -> Optional[str]:
    """None when it worked, otherwise the reason"""
    environment = {**os.environ, 'JAVA_OPTS': os.environ.get('JAVA_OPTS') or _DEFAULT_JAVA_OPTIONS,
                   **(variables or {})}
    java_home = resolve_java_home()
    if java_home:
        environment['JAVA_HOME'] = str(java_home)
        environment['PATH'] = f"{java_home / 'bin'}{os.pathsep}{environment.get('PATH', '')}"
    try:
        done = subprocess.run(command, cwd=str(cwd), env=environment, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired:
        return f'Joern exceeded {timeout} seconds'
    except OSError as error:
        return f'Joern did not start ({type(error).__name__})'
    if done.returncode != 0:
        return f'Joern exited with {done.returncode}'
    return None


def build_call_graph(repo_root: Path, language: str, timeout: int = _DEFAULT_TIMEOUT_SECONDS) -> CallGraph:
    """Stage sources > parse > export > link. A failure is reported in `not_checked`, never replaced by text search"""
    frontend, suffixes = LANGUAGES[language]
    joern = resolve_joern_bin()
    if not joern or is_from_repository(str(joern), repo_root):
        return _not_checked(language, 'Joern is not installed')
    parse = joern.with_name('joern-parse.bat' if os.name == 'nt' else 'joern-parse')
    with tempfile.TemporaryDirectory(prefix='procodewave-joern-') as folder:
        work = Path(folder)
        if not _stage(Path(repo_root), work / 'source', suffixes):
            return _not_checked(language, 'no source files')
        graph_file, export_file = work / 'cpg.bin', work / 'calls.tsv'
        reason = (_run([str(parse), str(work / 'source'), '--language', frontend, '-o', str(graph_file)], work, timeout)
                  or _run([str(joern), '--script', str(_SCRIPT)], work, timeout,
                          {'PROCODEWAVE_CPG_FILE': str(graph_file), 'PROCODEWAVE_CALLS_FILE': str(export_file)}))
        if reason or not export_file.exists():
            return _not_checked(language, reason or 'Joern wrote no result')
        return load_export(export_file.read_text(encoding='utf-8'), language)
