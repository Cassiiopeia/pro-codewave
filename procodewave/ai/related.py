"""Code related to a function other than by a call: same family, tests, places that name it"""
import re
from pathlib import Path
from typing import List, Optional, Tuple

from procodewave.core.callgraph import CallGraph, Function
from procodewave.repository_files import read_repository_lines
from procodewave.secret_files import is_secret_path

# roots every class shares: they would make unrelated classes siblings
_ROOT_CLASSES = {'object', 'builtins.object', 'java.lang.Object', 'kotlin.Any', 'ANY', 'Object', '<empty>'}
_TEST_PATH = re.compile(r'(^|/)(tests?|__tests__|androidTest|testFixtures|spec)/|(^|/)test_[^/]*$|'
                        r'(_test|_spec|\.test|\.spec)\.\w+$|Tests?\.(java|kt|cs)$')


def is_test_path(path: str) -> bool:
    return bool(_TEST_PATH.search(path))


def _ancestors(owner: str, graph: CallGraph) -> set:
    seen: set = set()
    waiting = [owner]
    while waiting:
        for parent in (graph.parents or {}).get(waiting.pop(), []):
            if parent not in seen and parent not in _ROOT_CLASSES:
                seen.add(parent)
                waiting.append(parent)
    return seen


def family(graph: CallGraph, function: Function) -> Optional[Tuple[List[Function], List[Function]]]:
    """(definitions it overrides, other implementations). None: inheritance is not known"""
    if graph.parents is None:
        return None
    if not function.owner:
        return [], []
    above = _ancestors(function.owner, graph)
    overridden, others = [], []
    for other in graph.functions.values():
        if other.name != function.name or other.id == function.id or not other.owner or other.owner == function.owner:
            continue
        theirs = _ancestors(other.owner, graph)
        if other.owner in above:
            overridden.append(other)
        elif function.owner in theirs or above & theirs:
            others.append(other)
    return overridden, others


def naming(graph: CallGraph, repo_root: Path, name: str) -> List[Function]:
    """Functions whose text names `name`. A mention, not a proven call"""
    word = re.compile(r'(?<![\w$])%s(?![\w$])' % re.escape(name))
    found = []
    for function in graph.functions.values():
        if function.name == name or function.name.startswith('<') or is_secret_path(function.file):
            continue
        body = read_repository_lines(repo_root, function.file)[function.line - 1:function.end_line]
        if any(word.search(line) for line in body):
            found.append(function)
    return found
