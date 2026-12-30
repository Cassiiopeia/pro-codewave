"""Code related to a function other than by a call: same family, tests, places that name it"""
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from procodewave.core.callgraph import CallGraph, Function
from procodewave.repository_files import read_repository_lines
from procodewave.secret_files import is_secret_path

# roots every class shares: they would make unrelated classes siblings
_ROOT_CLASSES = {'object', 'builtins.object', 'java.lang.Object', 'kotlin.Any', 'ANY', 'Object', '<empty>'}
_WORD = re.compile(r'[\w$]+')
_TEST_PATH = re.compile(r'(^|/)(tests?|__tests__|androidTest|testFixtures|integration_test|test_driver|spec)/|(^|/)test_[^/]*$|'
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


class NameIndex:
    """Name > functions whose text names it. Built once, reading each file once. A mention, not a proven call"""

    def __init__(self, graph: CallGraph, repo_root: Path):
        by_file: Dict[str, List[Function]] = {}
        for function in graph.functions.values():
            if not function.name.startswith('<') and not is_secret_path(function.file):
                by_file.setdefault(function.file, []).append(function)
        self._found: Dict[str, List[Function]] = {}
        for file, functions in by_file.items():
            words = [set(_WORD.findall(line)) for line in read_repository_lines(repo_root, file)]
            for function in functions:
                for word in set().union(*words[function.line - 1:function.end_line]):
                    self._found.setdefault(word, []).append(function)

    def naming(self, name: str) -> List[Function]:
        return [f for f in self._found.get(name, []) if f.name != name]
