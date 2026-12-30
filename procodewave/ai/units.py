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
from .material import NO_EARLIER_NAME, Material, label, prepare
from .related import is_test_path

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
    gone_in_file: List[str] = field(default_factory=list)  # with `before` None: one of these may be its old name

    def render(self) -> str:
        gone = f'. Gone from the same file: {", ".join(self.gone_in_file)}' if self.gone_in_file else ''
        parts = [f'## {self.id}  [{self.file}:{self.line}]\n### before\n{self.before or f"({NO_EARLIER_NAME}{gone})"}\n'
                 f'### after\n{self.after or "(no function of this name now: removed, or renamed)"}\n']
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

    def one_of(self, function: Function, other: Function, kind: str) -> int:
        """How many targets the call between them may reach; 1 for certain and for non call relations"""
        if kind not in ('caller', 'callee'):
            return 1
        side = 'callee' if kind == 'caller' else 'caller'
        return min((c.alternatives for c in self.graph.calls
                    if getattr(c, side) == function.id and getattr(c, kind) == other.id), default=1)

    def neighbors(self, function: Function, kind: str) -> List[Neighbor]:
        found, note = self.material.of_kind(kind, function)
        if 'NOT CHECKED' in note:
            self.not_shown[f'{kind} of {function.id}'] = note.split('NOT CHECKED: ', 1)[1].strip()
        items = [(other, role, focus, 1) for other, role, focus in found]
        if kind == 'caller' and self.depth > 1:
            items += [(self.graph.functions[call.caller], f'{kind} of {function.name}', [call.line], step)
                      for step, call in self.graph.callers_of(function.id, self.depth)
                      if step > 1 and call.caller in self.graph.functions]
        items = [item for item in items if not is_secret_path(item[0].file)]
        if kind == 'caller' and not is_test_path(function.file):
            # tests have their own list: here they would push real callers past the limit
            items = [item for item in items if not is_test_path(item[0].file)]
        if kind in ('caller', 'callee'):
            items.sort(key=lambda item: (item[3], self.one_of(function, item[0], kind)))  # near, then certain
        if len(items) > _MAXIMUM_NEIGHBORS:
            self.not_shown[f'{kind}s of {function.id}'] = 'count limit: ' + ', '.join(
                label(item[0]) for item in items[_MAXIMUM_NEIGHBORS:][:12])
        shown = []
        for other, role, focus, step in items[:_MAXIMUM_NEIGHBORS]:
            source, is_cut = self.body(other, focus, _MAXIMUM_NEIGHBOR_LINES)
            relation = 'test (call not confirmed)' if 'NOT confirmed' in role else kind
            if kind == 'sibling' and role.startswith('parent'):
                relation = 'parent'
            shown.append(Neighbor(other.id, other.file, other.line, source, relation, step,
                                  self.one_of(function, other, kind), is_cut))
        return shown

    def unit(self, function: Function) -> Unit:
        change = self.material.change_of(function.file)
        after = self.body(function, change.touched, _MAXIMUM_CHANGED_LINES)[0]
        before = self.before(function)
        gone = self.material.gone_from(function.file) if before is None else []
        return Unit(function.id, function.file, function.line, before, after,
                    self.neighbors(function, 'caller'), self.neighbors(function, 'callee'),
                    self.neighbors(function, 'parent') + self.neighbors(function, 'sibling'),
                    self.neighbors(function, 'test'),
                    sorted({c.caller for c in self.graph.uncertain_callers_of(function.id)}), gone)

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


# the last preparation: collect and lookup_for of one review must not trace twice (minutes on a large repository)
_last: Optional[Tuple[tuple, CallGraph, Material]] = None


def _prepared(repo_root: Path, base_commit: str, head: str, graph: CallGraph, diff: str) -> Material:
    global _last
    key = (str(repo_root), base_commit, head, diff)
    if _last is None or _last[0] != key or _last[1] is not graph:
        _last = (key, graph, prepare(Path(repo_root), diff, graph, 0, base_commit, head))
    return _last[2]


def collect(repo_root: Path, base_commit: str, head: str, graph: CallGraph, diff: str,
            depth: int = 1) -> Tuple[List[Unit], List[Tuple[str, str]]]:
    """(units, [(name, why it is not shown)]). The working tree must be at `head`"""
    builder = _Builder(_prepared(repo_root, base_commit, head, graph, diff), depth)
    units = [builder.unit(f) for f in builder.material.changed()] + builder.removed() + builder.outside()
    return units, list(builder.not_shown.items())


def traced_graph(repo_root: Path, base_commit: str, head: str, graph: CallGraph, diff: str) -> CallGraph:
    """The graph the units come from: every traced language of the change, merged"""
    return _prepared(repo_root, base_commit, head, graph, diff).graph


def lookup_for(repo_root: Path, base_commit: str, head: str, graph: CallGraph, diff: str,
               libraries: Libraries) -> Callable[[List[str], Set[str]], Tuple[str, Dict[str, str]]]:
    """lookup(requests, shown) > (text, {request: status}). Keeps no state: same request, same answer"""
    material = _prepared(repo_root, base_commit, head, graph, diff)
    return lambda requests, shown: answer(material, libraries, requests, shown)
