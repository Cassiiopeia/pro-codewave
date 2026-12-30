"""What a diff changed on both sides, and the base version of the changed files read from git objects"""
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Set

from procodewave.core.callgraph import CallGraph
from procodewave.diff_reader import run_git
from procodewave.engines import joern
from procodewave.secret_files import is_secret_path

_HEADER = re.compile(r'^diff --git a/(.*) b/(.*)$')
_HUNK = re.compile(r'^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@')


@dataclass
class Change:
    old_path: str  # '' for an added file
    new_path: str  # '' for a deleted file
    added: Dict[int, str] = field(default_factory=dict)    # new line number > text
    removed: Dict[int, str] = field(default_factory=dict)  # old line number > text
    touched: Set[int] = field(default_factory=set)         # new side positions, removals included


@dataclass
class BaseVersion:
    graph: CallGraph
    lines: Dict[str, List[str]]   # old path > source lines
    unreadable: Dict[str, str]    # old path > why


def parse_changes(diff_text: str) -> List[Change]:
    changes: List[Change] = []
    old = new = 0
    in_hunk = False
    for raw in diff_text.split('\n'):
        line = raw.rstrip('\r')
        header = _HEADER.match(line)
        if header:
            changes.append(Change(header.group(1), header.group(2)))
            in_hunk = False
            continue
        if not changes:
            continue
        change, hunk = changes[-1], _HUNK.match(line)
        if hunk:
            old, new, in_hunk = int(hunk.group(1)), int(hunk.group(2)), True
        elif not in_hunk:
            if line.startswith('new file'):
                change.old_path = ''
            elif line.startswith('deleted file'):
                change.new_path = ''
        elif line.startswith('+'):
            change.added[new] = line[1:]
            change.touched.add(new)
            new += 1
        elif line.startswith('-'):
            change.removed[old] = line[1:]
            change.touched.add(new)
            old += 1
        elif line.startswith(' '):
            old, new = old + 1, new + 1
    return changes


def read_base(repo_root: Path, base: str, head: str, changes: List[Change], language: str,
              tracer: Callable[[Path, str], CallGraph] = joern.build_call_graph) -> BaseVersion:
    """Old versions of the changed files > the same tracer. Blobs only: no checkout, so no hook or filter runs"""
    if base.startswith('-') or head.startswith('-'):
        raise ValueError(f'A ref cannot start with `-`: {base} {head}')
    merged = run_git(repo_root, ['merge-base', base, head])
    revision = merged.stdout.strip() if merged.returncode == 0 else base
    suffixes = joern.LANGUAGES[language][1]
    lines: Dict[str, List[str]] = {}
    unreadable: Dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix='procodewave-base-') as folder:
        for change in changes:
            path = change.old_path
            if not path or not path.endswith(suffixes):
                continue
            if is_secret_path(path) or (change.new_path and is_secret_path(change.new_path)):
                unreadable[path] = 'secret file'
                continue
            blob = run_git(repo_root, ['cat-file', 'blob', f'{revision}:{path}'])
            target = Path(folder, path).resolve()
            if blob.returncode != 0 or Path(folder).resolve() not in target.parents:
                unreadable[path] = 'not readable at the base revision'
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(blob.stdout, encoding='utf-8')
            lines[path] = blob.stdout.splitlines()
        graph = tracer(Path(folder), language) if lines else CallGraph('none', language)
    return BaseVersion(graph, lines, unreadable)
