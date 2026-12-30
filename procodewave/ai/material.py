"""Material the diff does not show: source of the changed functions, their callers and callees"""
import re
from pathlib import Path
from typing import List, Optional

from procodewave.core.callgraph import ONE_OF, CallGraph, Function
from procodewave.core.diffutil import parse_diff
from procodewave.repository_files import read_repository_lines
from procodewave.secret_files import is_secret_path

_MAXIMUM_FUNCTION_LINES = 120
_MAXIMUM_NEIGHBORS = 8  # callers or callees shown per changed function
_TEST_FILE = re.compile(r'(?:^|/)(?:tests?|testing|t)/|(?:^|/)(?:test_[^/]*|[^/]*_test|conftest)\.py$')


def is_test_file(path: str) -> bool:
    return bool(_TEST_FILE.search(path))


class Material:
    """Function sources up to a character budget; says what was cut"""

    def __init__(self, repo_root: Path, graph: CallGraph, budget: int, has_tests: bool = True):
        self.repo_root, self.graph, self.budget = Path(repo_root), graph, budget
        self.has_tests = has_tests
        self.used, self.cut = 0, 0
        self.shown: set = set()
        self.parts: List[str] = []

    def add_function(self, function: Function, role: str) -> None:
        is_left_out = not self.has_tests and is_test_file(function.file)
        if function.id in self.shown or is_secret_path(function.file) or is_left_out:
            return
        lines = read_repository_lines(self.repo_root, function.file)[function.line - 1:function.end_line]
        source = '\n'.join(f'{function.line + i:5} {line}' for i, line in enumerate(lines[:_MAXIMUM_FUNCTION_LINES]))
        block = f'### {role}: {function.id}  [{function.file}:{function.line}]\n{source}\n'
        if self.used + len(block) > self.budget:
            self.cut += 1
            return
        self.shown.add(function.id)
        self.used += len(block)
        self.parts.append(block)

    def add_neighbors(self, function: Function, depth: int) -> None:
        for role, walk, side in (('caller', self.graph.callers_of, 'caller'), ('callee', self.graph.callees_of, 'callee')):
            for step, call in walk(function.id, depth)[:_MAXIMUM_NEIGHBORS * depth]:
                neighbor = self.graph.functions.get(getattr(call, side))
                if neighbor:
                    either = f', one of {call.alternatives} possible targets' if call.certainty == ONE_OF else ''
                    self.add_function(neighbor, f'{role}, {step} step(s) from {function.name}{either}')
        unsure = sorted({call.caller for call in self.graph.uncertain_callers_of(function.id)})
        if unsure:
            self.parts.append(f'Possible callers of {function.name}, NOT confirmed (no evidence): '
                              + ', '.join(unsure[:_MAXIMUM_NEIGHBORS]) + '\n')

    def find(self, name: str) -> List[Function]:
        """A name the model asked for > definitions (full name first, then short name or suffix)"""
        if name in self.graph.functions:
            return [self.graph.functions[name]]
        short = name.split('.')[-1].split('(')[0]
        return [f for f in self.graph.functions.values() if f.name == short][:3]

    def text(self) -> str:
        note = f'({self.cut} function(s) left out: size limit)\n' if self.cut else ''
        return '\n'.join(self.parts) + note


def changed_functions(diff_text: str, graph: CallGraph) -> List[Function]:
    found: List[Function] = []
    for diff_file in parse_diff(diff_text):
        if diff_file.is_deleted or not diff_file.added:
            continue
        found += [f for f in graph.functions_at(diff_file.path, [line for line, _ in diff_file.added])
                  if not f.name.startswith('<')]
    return found


def collect(repo_root: Path, diff_text: str, graph: CallGraph, depth: int, budget: int,
            has_tests: bool = True) -> Optional[Material]:
    material = Material(repo_root, graph, budget, has_tests)
    changed = changed_functions(diff_text, graph)
    if not has_tests:
        changed = [f for f in changed if not is_test_file(f.file)]
    for function in changed:  # all changed functions first, so the budget never drops them for a neighbor
        material.add_function(function, 'changed')
    for function in changed:
        material.add_neighbors(function, depth)
    return material
