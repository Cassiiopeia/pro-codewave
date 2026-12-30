"""Material the diff does not show: source of the changed functions, their callers and callees"""
from pathlib import Path
from typing import List, Optional, Tuple

from procodewave.core.callgraph import ONE_OF, CallGraph, Function
from procodewave.core.diffutil import parse_diff
from procodewave.repository_files import read_repository_lines
from procodewave.secret_files import is_secret_path

_MAXIMUM_FUNCTION_LINES = 120
_MAXIMUM_WANTED_LINES = 600   # changed or asked for: a cut function cannot be judged
_MAXIMUM_NEIGHBORS = 8  # callers or callees shown per changed function


class Material:
    """Function sources up to a character budget; says what was cut"""

    def __init__(self, repo_root: Path, graph: CallGraph, budget: int):
        self.repo_root, self.graph, self.budget = Path(repo_root), graph, budget
        self.used, self.cut = 0, 0
        self.shown: set = set()
        self.parts: List[str] = []

    def render(self, function: Function, role: str) -> Tuple[str, bool]:
        """(source block, whether lines were cut)"""
        lines = read_repository_lines(self.repo_root, function.file)[function.line - 1:function.end_line]
        limit = _MAXIMUM_WANTED_LINES if role in ('changed', 'requested') else _MAXIMUM_FUNCTION_LINES
        source = '\n'.join(f'{function.line + i:5} {line}' for i, line in enumerate(lines[:limit]))
        if len(lines) > limit:
            source += f'\n      ... {len(lines) - limit} more lines not shown'
        return f'### {role}: {function.id}  [{function.file}:{function.line}]\n{source}\n', len(lines) > limit

    def add_function(self, function: Function, role: str) -> None:
        if function.id in self.shown or is_secret_path(function.file):
            return
        block, _ = self.render(function, role)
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

    def find(self, request: str) -> List[Function]:
        """`name`, `Class.name` or `path/file.py:Class.name` > definitions; a class or file that is named must match"""
        if request in self.graph.functions:
            return [self.graph.functions[request]]
        words = request.split()[0].split('(')[0] if request.strip() else ''
        path, _, dotted = words.rpartition(':')
        parts = [p for p in dotted.split('.') if p]
        if not parts:
            return []
        name, qualifiers = parts[-1], parts[:-1]
        found = [f for f in self.graph.functions.values() if f.name == name and (not path or f.file.endswith(path))]
        if qualifiers:
            # `module.function` has no class: fall back to the file name
            in_class = [f for f in found if f.owner.split('.')[-1] == qualifiers[-1]]
            found = in_class or [f for f in found if f.file.rsplit('/', 1)[-1] == qualifiers[-1] + '.py']
        return found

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


def collect(repo_root: Path, diff_text: str, graph: CallGraph, depth: int, budget: int) -> Optional[Material]:
    material = Material(repo_root, graph, budget)
    changed = changed_functions(diff_text, graph)
    for function in changed:  # all changed functions first, so the budget never drops them for a neighbor
        material.add_function(function, 'changed')
    for function in changed:
        material.add_neighbors(function, depth)
    return material
