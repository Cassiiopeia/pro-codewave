"""One unit per changed function, each complete on its own: nothing is left out as "already shown" elsewhere"""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from procodewave.core.callgraph import CallGraph, Function
from procodewave.repository_files import read_repository_lines
from procodewave.secret_files import is_secret_path

from .excerpt import excerpt
from .library import Libraries
from .lookup import answer
from .material import Material, prepare

_MAXIMUM_CHANGED_LINES = 600
_MAXIMUM_NEIGHBOR_LINES = 120
_MAXIMUM_NEIGHBORS = 8  # of one relation per unit
_NOT_CHECKED = 'NOT CHECKED: '  # never None: None means the side does not exist


@dataclass
class Neighbor:
    id: str
    file: str
    line: int
    source: str
    relation: str  # caller, callee, parent, sibling, test, test (call not confirmed)
    steps: int = 1
    one_of: int = 1  # how many targets share the call; 1: certain
    is_cut: bool = False


@dataclass
class Unit:
    id: str  # function id, or `outside:path` for changed lines that belong to no function
    file: str
    line: int
    before: Optional[str]  # None: new
    after: Optional[str]   # None: removed
    callers: List[Neighbor] = field(default_factory=list)
    callees: List[Neighbor] = field(default_factory=list)
    siblings: List[Neighbor] = field(default_factory=list)  # parents too, told apart by `relation`
    tests: List[Neighbor] = field(default_factory=list)
    uncertain_callers: List[str] = field(default_factory=list)

    def render(self) -> str:
        parts = [f'## {self.id}  [{self.file}:{self.line}]\n### before\n{self.before or "(new)"}\n'
                 f'### after\n{self.after or "(removed)"}\n']
        for neighbor in self.callers + self.callees + self.siblings + self.tests:
            either = f', one of {neighbor.one_of} possible targets' if neighbor.one_of > 1 else ''
            parts.append(f'### {neighbor.relation} ({neighbor.steps} step{either}): {neighbor.id}  '
                         f'[{neighbor.file}:{neighbor.line}]\n{neighbor.source}\n')
        if self.uncertain_callers:
            parts.append('Possible callers, NOT confirmed: ' + ', '.join(self.uncertain_callers) + '\n')
        return ''.join(parts)


class _Builder:
    def __init__(self, material: Material, depth: int):
        self.material, self.graph, self.depth = material, material.graph, depth
        self.not_shown: Dict[str, str] = dict(material.left_out)

    def body(self, function: Function, focus, limit: int, lines=None) -> Tuple[str, bool]:
        source = lines if lines is not None else read_repository_lines(self.material.repo_root, function.file)
        return excerpt(source[function.line - 1:function.end_line], function.line, focus, limit)

    def before(self, function: Function) -> Optional[str]:
        material = self.material
        change = material.change_of(function.file)
        if change and not change.old_path:
            return None
        if not material.base or not change or change.old_path in material.base.unreadable:
            reason = (material.base.unreadable.get(change.old_path) if material.base and change else None) \
                or 'the base version was not read'
            self.not_shown[f'before {function.id}'] = reason
            return _NOT_CHECKED + reason
        old = material._same(function, material.base.graph.functions.values(), change.old_path)
        if not old:
            return None
        return self.body(old, change.removed, _MAXIMUM_CHANGED_LINES, material.base.lines[change.old_path])[0]

    def neighbors(self, function: Function, kind: str) -> List[Neighbor]:
        found, note = self.material.of_kind(kind, function)
        if 'NOT CHECKED' in note:
            self.not_shown[f'{kind} of {function.id}'] = 'the tracer does not report inheritance'
        items = [(other, role, focus, 1) for other, role, focus in found]
        if kind == 'caller' and self.depth > 1:
            items += [(self.graph.functions[call.caller], f'{kind} of {function.name}', [call.line], step)
                      for step, call in self.graph.callers_of(function.id, self.depth)
                      if step > 1 and call.caller in self.graph.functions]
        items = [item for item in items if not is_secret_path(item[0].file)]
        if len(items) > _MAXIMUM_NEIGHBORS:
            self.not_shown[f'{kind}s of {function.id}'] = 'count limit: ' + ', '.join(
                item[0].id for item in items[_MAXIMUM_NEIGHBORS:][:12])
        shown = []
        for other, role, focus, step in items[:_MAXIMUM_NEIGHBORS]:
            source, is_cut = self.body(other, focus, _MAXIMUM_NEIGHBOR_LINES)
            side = 'callee' if kind == 'caller' else 'caller'
            targets = [call.alternatives for call in self.graph.calls
                       if kind in ('caller', 'callee') and getattr(call, side) == function.id
                       and getattr(call, kind) == other.id]
            relation = 'test (call not confirmed)' if 'NOT confirmed' in role else kind
            if kind == 'sibling' and role.startswith('parent'):
                relation = 'parent'
            shown.append(Neighbor(other.id, other.file, other.line, source, relation, step,
                                  min(targets, default=1), is_cut))
        return shown

    def unit(self, function: Function) -> Unit:
        change = self.material.change_of(function.file)
        after = self.body(function, change.touched, _MAXIMUM_CHANGED_LINES)[0]
        return Unit(function.id, function.file, function.line, self.before(function), after,
                    self.neighbors(function, 'caller'), self.neighbors(function, 'callee'),
                    self.neighbors(function, 'parent') + self.neighbors(function, 'sibling'),
                    self.neighbors(function, 'test'),
                    sorted({c.caller for c in self.graph.uncertain_callers_of(function.id)}))

    def removed(self) -> List[Unit]:
        base = self.material.base
        return [Unit(old.id, old.file, old.line,
                     self.body(old, change.removed, _MAXIMUM_CHANGED_LINES, base.lines[change.old_path])[0], None,
                     uncertain_callers=[f.id for f in self.material.naming(old.name)])
                for old, change in self.material.removed()]

    def outside(self) -> List[Unit]:
        units = []
        for change in self.material.changes:
            path = change.new_path or change.old_path
            block = self.material.outside(path) if path else ''
            if block:
                lines = block.split('\n')[1:]
                sides = ['\n'.join(x for x in lines if x[5:7] == f' {sign}') or None for sign in '-+']
                units.append(Unit(f'outside:{path}', path, int(next(x for x in lines if x)[:5]), *sides))
        return units


def collect(repo_root: Path, base_commit: str, head: str, graph: CallGraph, diff: str,
            depth: int = 1) -> Tuple[List[Unit], List[Tuple[str, str]]]:
    """(units, [(name, why it is not shown)]). The working tree must be at `head`"""
    builder = _Builder(prepare(Path(repo_root), diff, graph, 0, base_commit, head), depth)
    units = [builder.unit(f) for f in builder.material.changed()] + builder.removed() + builder.outside()
    return units, list(builder.not_shown.items())


def lookup_for(repo_root: Path, base_commit: str, head: str, graph: CallGraph, diff: str,
               libraries: Libraries) -> Callable[[List[str], Set[str]], Tuple[str, Dict[str, str]]]:
    """lookup(requests, shown) > (text, {request: status}). Keeps no state: same request, same answer"""
    material = prepare(Path(repo_root), diff, graph, 0, base_commit, head)
    return lambda requests, shown: answer(material, libraries, requests, shown)
