"""What a diff changed on both sides, and the base version of the changed files read from git objects"""
import codecs
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Set

from procodewave.core.callgraph import CallGraph
from procodewave.core.lines import split_lines
from procodewave.diff_reader import run_git
from procodewave.engines import joern
from procodewave.secret_files import is_secret_path

# git quotes a name holding a tab, quote, backslash or control character
_HEADER = re.compile(r'^diff --git ("a/(?:[^"\\]|\\.)*"|a/.*?) ("b/(?:[^"\\]|\\.)*"|b/.*)$')
_HUNK = re.compile(r'^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@')


@dataclass
class Change:
    old_path: str  # '' for an added file
    new_path: str  # '' for a deleted file
    added: Dict[int, str] = field(default_factory=dict)    # new line number > text
    removed: Dict[int, str] = field(default_factory=dict)  # old line number > text
    touched: Set[int] = field(default_factory=set)         # new side positions, removals included
    unread: str = ''                                       # header that could not be read


@dataclass
class BaseVersion:
    graph: CallGraph
    lines: Dict[str, List[str]]   # old path > source lines
    unreadable: Dict[str, str]    # old path > why


def _unquote(name: str) -> str:
    """`"a/x\\ty"` > `x<tab>y`"""
    if name.startswith('"'):
        name = codecs.escape_decode(name[1:-1].encode('utf-8'))[0].decode('utf-8', 'replace')
    return name[2:]


def parse_changes(diff_text: str) -> List[Change]:
    changes: List[Change] = []
    old = new = 0
    in_hunk = False
    for raw in diff_text.split('\n'):
        line = raw.rstrip('\r')
        header = _HEADER.match(line)
        if header:
            changes.append(Change(_unquote(header.group(1)), _unquote(header.group(2))))
            in_hunk = False
            continue
        if line.startswith('diff --git '):
            changes.append(Change('', '', unread=line[len('diff --git '):]))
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
            lines[path] = split_lines(blob.stdout)
        graph = tracer(Path(folder), language) if lines else CallGraph('none', language)
    return BaseVersion(graph, lines, unreadable)


def other_languages(changes: List[Change], language: str) -> List[str]:
    """Other languages of the same tracer that the change also touches"""
    paths = [c.new_path or c.old_path for c in changes]
    return [other for other, (_, suffixes) in joern.LANGUAGES.items()
            if other != language and any(p.endswith(suffixes) for p in paths)]


def merge_graphs(graphs: List[CallGraph]) -> CallGraph:
    """One graph per language > one graph. Calls across languages are not linked"""
    first = graphs[0]
    if len(graphs) == 1:
        return first
    known = [g.parents for g in graphs if g.parents is not None]
    return CallGraph(engine=first.engine, language=first.language,
                     functions={i: f for g in graphs for i, f in g.functions.items()},
                     calls=[c for g in graphs for c in g.calls],
                     entry_points=[e for g in graphs for e in g.entry_points],
                     not_checked=[m for g in graphs for m in g.not_checked],
                     parents={k: v for parents in known for k, v in parents.items()} if known else None)


def read_bases(repo_root: Path, base: str, head: str, changes: List[Change], languages: List[str]) -> BaseVersion:
    versions = [read_base(repo_root, base, head, changes, language) for language in languages]
    return BaseVersion(merge_graphs([v.graph for v in versions]),
                       {path: lines for v in versions for path, lines in v.lines.items()},
                       {path: why for v in versions for path, why in v.unreadable.items()})
