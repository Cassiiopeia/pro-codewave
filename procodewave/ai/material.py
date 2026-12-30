"""Material the diff does not show. One format for every traced language

Blocks: changed (after and before), removed, outside a function, caller, callee, parent, sibling, test, left out
"""
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from procodewave.core.callgraph import ONE_OF, CallGraph, Function
from procodewave.engines import tracers
from procodewave.repository_files import read_repository_lines
from procodewave.secret_files import is_secret_path

from .changes import BaseVersion, Change, merge_graphs, parse_changes, read_bases
from .excerpt import excerpt
from .related import NameIndex, family, is_test_path

KINDS = ('before', 'caller', 'callee', 'parent', 'sibling', 'test', 'outside')
_MAXIMUM_FUNCTION_LINES = 120
_MAXIMUM_WANTED_LINES = 600   # changed or asked for: a cut function cannot be judged
_MAXIMUM_NEIGHBORS = 8  # functions of one kind shown per changed function
_COMPONENT = re.compile(r'component\d+')
NO_EARLIER_NAME = 'no function of this name in the base version (new, or renamed)'
_UNKNOWN_FAMILY = 'NOT CHECKED: this tracer does not report inheritance'


def _is_generated(function: Function) -> bool:
    """Code nobody wrote: module blocks and Kotlin data class `componentN`"""
    return function.name.startswith('<') or bool(_COMPONENT.fullmatch(function.name))


def label(function: Function) -> str:
    """The id, with the name when the id does not carry it (TypeScript ids are `file:position`)"""
    return function.id if function.name in function.id else f'{function.id} ({function.name})'


def _short_owner(function: Function) -> str:
    """Class name alone. Owners are `pkg.Class`, `file.ts:Class` or `file.dart::Class` depending on the tracer"""
    return re.split(r'[.:#]', function.owner)[-1]


class Material:
    """Blocks up to a character budget; whatever did not get in is named with the reason"""

    def __init__(self, repo_root: Path, graph: CallGraph, budget: int,
                 base: Optional[BaseVersion] = None, changes: Sequence[Change] = ()):
        self.repo_root, self.graph, self.budget = Path(repo_root), graph, budget
        self.base, self.changes = base, list(changes)
        self.used = 0
        self.shown: set = set()      # head function ids already sent
        self.parts: List[str] = []
        self.left_out: Dict[str, str] = {}
        self._index: Optional[NameIndex] = None

    def naming(self, name: str) -> List[Function]:
        self._index = self._index or NameIndex(self.graph, self.repo_root)
        return self._index.naming(name)

    def note_untraced(self, failed: Dict[str, str]) -> None:
        """A changed file with no traced function would otherwise be silent: only the diff shows it"""
        old = self.base.graph.functions.values() if self.base else []
        traced = {f.file for f in [*self.graph.functions.values(), *old] if not _is_generated(f)}
        for change in self.changes:
            path = change.new_path or change.old_path
            if change.unread:
                self.left_out[change.unread] = 'file name could not be read from the diff header'
            elif is_secret_path(path):
                self.left_out[path] = 'secret file'
            elif change.new_path not in traced and change.old_path not in traced:
                language = next(iter(tracers.languages_of([path])), '')
                reason = (f'NOT CHECKED, {failed[language]}' if language in failed
                          else 'tracing found no function in it' if language else 'not a traced language')
                self.left_out[path] = f'{reason}: only the diff shows this change'

    # ---- one block ----

    def render(self, function: Function, role: str, focus: Iterable[int] = (),
               lines: Optional[List[str]] = None) -> Tuple[str, bool]:
        """(source block, whether lines were cut). `lines`: the file, when it is not the working tree one"""
        source = lines if lines is not None else read_repository_lines(self.repo_root, function.file)
        limit = _MAXIMUM_WANTED_LINES if role.startswith(('changed', 'removed', 'requested')) else _MAXIMUM_FUNCTION_LINES
        body, is_cut = excerpt(source[function.line - 1:function.end_line], function.line, focus, limit)
        return f'### {role}: {function.id}  [{function.file}:{function.line}]\n{body}\n', is_cut

    def _append(self, block: str, label: str) -> bool:
        if self.used + len(block) > self.budget:
            self.left_out[label] = 'size limit'
            return False
        self.used += len(block)
        self.parts.append(block)
        return True

    def add_function(self, function: Function, role: str, focus: Iterable[int] = ()) -> None:
        if function.id in self.shown:
            return
        if is_secret_path(function.file):
            self.left_out[function.file] = 'secret file'
        elif self._append(self.render(function, role, focus)[0], f'{role}: {function.id}'):
            self.shown.add(function.id)

    # ---- both sides of the change ----

    def change_of(self, path: str) -> Optional[Change]:
        return next((c for c in self.changes if c.new_path == path), None)

    def changed(self) -> List[Function]:
        found: Dict[str, Function] = {}
        for change in self.changes:
            for function in self.graph.functions_at(change.new_path, change.touched):
                if not _is_generated(function):
                    found[function.id] = function
        return list(found.values())

    def _same(self, function: Function, pool: Iterable[Function], path: str) -> Optional[Function]:
        """The same definition on the other side: same name and class, nearest position among overloads"""
        same = [f for f in pool if f.file == path and f.name == function.name
                and _short_owner(f) == _short_owner(function)]
        exact = [f for f in same if f.id == function.id]
        return min(exact or same, key=lambda f: abs(f.line - function.line), default=None)

    def before(self, function: Function) -> str:
        change = self.change_of(function.file)
        if change and not change.old_path:
            return f'before {function.id}: new file\n'
        if not self.base or not change:
            return f'before {function.id}: NOT CHECKED, the base version was not read\n'
        if change.old_path in self.base.unreadable:
            return f'before {function.id}: NOT CHECKED, {self.base.unreadable[change.old_path]}\n'
        old = self._same(function, self.base.graph.functions.values(), change.old_path)
        if not old:
            gone = self.gone_from(function.file)
            also = f'. Gone from the same file: {", ".join(gone)}' if gone else ''
            return f'before {function.id}: {NO_EARLIER_NAME}{also}\n'
        return self.render(old, 'changed, before', change.removed, self.base.lines[change.old_path])[0]

    def removed(self) -> List[Tuple[Function, Change]]:
        if not self.base:
            return []
        gone = []
        for change in self.changes:
            for old in self.base.graph.functions.values():
                if old.file == change.old_path and not _is_generated(old) \
                        and not self._same(old, self.graph.functions.values(), change.new_path):
                    gone.append((old, change))
        return gone

    def gone_from(self, path: str) -> List[str]:
        """Functions of the base version that the file no longer has: a new name may be one of them renamed"""
        return [label(old) for old, change in self.removed() if change.new_path == path]

    def outside(self, path: str = '') -> str:
        """Changed lines that belong to no function: constants, fields, settings, annotations"""
        blocks = []
        # an exact path wins: `a.py` must not take `src/a.py` with it
        is_exact = any(path == (c.new_path or c.old_path) for c in self.changes)
        for change in self.changes:
            name = change.new_path or change.old_path
            if is_secret_path(name) or (path and name != path and (is_exact or not name.endswith('/' + path))):
                continue
            sides = []
            for sign, lines, graph, file in (('-', change.removed, self.base and self.base.graph, change.old_path),
                                             ('+', change.added, self.graph, change.new_path)):
                if graph is None or not any(f.file == file for f in graph.functions.values()):
                    continue  # nothing traced in this file: the diff itself is all there is
                spans = [(f.line, f.end_line) for f in graph.functions.values()
                         if f.file == file and not f.name.startswith('<')]
                sides += [f'{number:5} {sign}{text}' for number, text in sorted(lines.items())
                          if text.strip() and not any(a <= number <= b for a, b in spans)]
            if sides:
                blocks.append(f'### outside any function: {name}\n' + '\n'.join(sides) + '\n')
        return ''.join(blocks)

    # ---- related code, by kind ----

    def of_kind(self, kind: str, function: Function) -> Tuple[List[Tuple[Function, str, List[int]]], str]:
        """([(function, role, lines of interest)], note). The note says so when there is none or it is unknown"""
        name = function.name
        found: List[Tuple[Function, str, List[int]]] = []
        note = ''
        if kind in ('caller', 'callee'):
            walk, side = ((self.graph.callers_of, 'caller') if kind == 'caller' else (self.graph.callees_of, 'callee'))
            calls = sorted(walk(function.id, 1), key=lambda item: (self._is_test(getattr(item[1], side)),
                                                                   item[1].alternatives))
            for step, call in calls:
                neighbor = self.graph.functions.get(getattr(call, side))
                if neighbor:
                    either = f', one of {call.alternatives} possible targets' if call.certainty == ONE_OF else ''
                    focus = [call.line] if kind == 'caller' else []
                    found.append((neighbor, f'{kind} of {name} ({step} step){either}', focus))
            if kind == 'caller':
                unsure = sorted({c.caller for c in self.graph.uncertain_callers_of(function.id)})
                if unsure:
                    note = (f'Possible callers of {name}, NOT confirmed (no evidence): '
                            + ', '.join(unsure[:_MAXIMUM_NEIGHBORS]) + '\n')
        elif kind in ('parent', 'sibling'):
            related = family(self.graph, function)
            if related is None:
                return [], f'{kind} of {name}: {_UNKNOWN_FAMILY}\n'
            found = [(f, f'{kind} of {name}', []) for f in related[kind == 'sibling']]
        elif kind == 'test' and function.file.endswith(tracers.suffixes_of('dart')):
            return [], f'test of {name}: NOT CHECKED: the Dart tracer does not read test folders\n'
        elif kind == 'test':
            calls = {c.caller for c in self.graph.calls if c.callee == function.id}
            tests = [f for f in self.graph.functions.values() if f.id in calls and is_test_path(f.file)]
            found = [(f, f'test calling {name}', []) for f in tests]
            found += [(f, f'test naming {name}, call NOT confirmed', [])
                      for f in self.naming(name) if is_test_path(f.file) and f not in tests]
        merged: Dict[str, Tuple[Function, str, List[int]]] = {}
        for other, role, focus in found:
            merged.setdefault(other.id, (other, role, []))[2].extend(focus)
        found = list(merged.values())
        if not found and not note:
            note = f'{kind} of {name}: none found in the traced files\n'
        return found, note

    def _is_test(self, function_id: str) -> bool:
        function = self.graph.functions.get(function_id)
        return bool(function) and is_test_path(function.file)

    def add_kind(self, kind: str, function: Function) -> None:
        found, note = self.of_kind(kind, function)
        for neighbor, role, focus in found[:_MAXIMUM_NEIGHBORS]:
            self.add_function(neighbor, role, focus)
        if len(found) > _MAXIMUM_NEIGHBORS:
            names = ', '.join(label(f) for f, _, _ in found[_MAXIMUM_NEIGHBORS:][:12])
            self.left_out[f'{len(found) - _MAXIMUM_NEIGHBORS} more {kind} of {function.name}'] = f'count limit: {names}'
        if note:
            self._append(note, f'note on {kind} of {function.name}')

    def find(self, request: str) -> List[Function]:
        """`name`, `Class.name`, `Class::name` or `path:Class.name` > definitions; what is named must match"""
        if request in self.graph.functions:
            return [self.graph.functions[request]]
        words = request.split()[0].split('(')[0] if request.strip() else ''
        path, _, dotted = words.replace('::', '.').replace('#', '.').rpartition(':')
        parts = [p for p in dotted.split('.') if p]
        if not parts:
            return []
        name, qualifiers = parts[-1], parts[:-1]
        found = [f for f in self.graph.functions.values()
                 if f.name == name and (not path or f.file == path or f.file.endswith('/' + path))]
        if qualifiers:
            # `module.function` has no class: fall back to the file name
            in_class = [f for f in found if _short_owner(f) == qualifiers[-1]]
            found = in_class or [f for f in found if Path(f.file).stem == qualifiers[-1]]
        return found

    def text(self) -> str:
        notes = ''.join(f'- {label}: {reason}\n' for label, reason in self.left_out.items())
        return '\n'.join(self.parts) + (f'### left out\n{notes}' if notes else '')


def prepare(repo_root: Path, diff_text: str, graph: CallGraph, budget: int,
            base: str = '', head: str = 'HEAD') -> Material:
    """Both sides traced (every traced language the change touches) and what cannot be shown noted"""
    changes = parse_changes(diff_text)
    others = [language for language in tracers.languages_of(c.new_path or c.old_path for c in changes)
              if language != graph.language]
    languages = [graph.language, *others]
    graphs = [graph] + [tracers.build_graph(Path(repo_root), language) for language in others]
    failed = {language: traced.not_checked[0] for language, traced in zip(languages, graphs)
              if not traced.functions and traced.not_checked}
    graph = merge_graphs(graphs)
    old = read_bases(Path(repo_root), base, head, changes, languages) if base else None
    material = Material(repo_root, graph, budget, old, changes)
    for message in graph.not_checked + (old.graph.not_checked if old else []):
        material.left_out[message] = 'tracing'
    material.note_untraced(failed)
    return material


def collect(repo_root: Path, diff_text: str, graph: CallGraph, depth: int, budget: int,
            base: str = '', head: str = 'HEAD') -> Material:
    material = prepare(repo_root, diff_text, graph, budget, base, head)
    graph, old = material.graph, material.base
    changed = material.changed()
    # changed code first, so the budget never drops it for a neighbor
    for function in changed:
        material.add_function(function, 'changed, after', material.change_of(function.file).touched)
        material._append(material.before(function), f'before: {function.id}')
    for function, change in material.removed():
        block = material.render(function, 'removed', change.removed, old.lines[change.old_path])[0]
        material._append(block, f'removed: {function.id}')
        mentions = [f.id for f in material.naming(function.name)]
        if mentions:
            material._append(f'Still naming the removed {function.name}: {", ".join(mentions[:_MAXIMUM_NEIGHBORS])}\n',
                             f'mentions of {function.name}')
    material._append(material.outside(), 'changes outside functions')
    for function in changed:
        for kind in ('caller', 'callee', 'parent', 'sibling', 'test'):
            material.add_kind(kind, function)
        for further in (graph.callers_of(function.id, depth) if depth > 1 else []):
            if further[0] > 1 and further[1].caller in graph.functions:
                material.add_function(graph.functions[further[1].caller],
                                      f'caller of {function.name} ({further[0]} steps)', [further[1].line])
    return material
