"""Dart / Flutter > common call graph, from the call hierarchy of the Dart analysis server.
What it does not report is asked one by one and stays uncertain when unresolved. The repository is only read."""
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse
from urllib.request import url2pathname

from procodewave.core.callgraph import CallGraph, Function, RawCall, link_calls
from procodewave.core.trust import is_from_repository
from procodewave.engines.dart_lsp import DartServer, DartServerError
from procodewave.engines.dart_project import (Mirror, build_mirror, flutter_root, unit_dependencies, unit_of,
                                             version_key)
from procodewave.engines.dart_source import call_sites, is_code, is_on_this, is_super_call, mask
from procodewave.repository import get_procodewave_home

GENERATED_FILE = re.compile(r'\.(g|freezed|gr|mocks|config|pb|pbenum|pbjson)\.dart$')
# generators that keep a plain name (gen-l10n, slang, bridges) say so at the top of the file
_GENERATED_HEADER = re.compile(r'generated (file|code)|do not (edit|modify)|ignore_for_file:\s*type=lint', re.I)
_HEADER_LINES = 12
_TEST_DIRS = frozenset(('test', 'integration_test', 'test_driver'))

# LSP SymbolKind
_CLASS_KINDS = frozenset((5, 10, 11))
_FUNCTION_KINDS = frozenset((6, 7, 9, 12))
_VARIABLE_KINDS = frozenset((8, 13, 14))

# an unresolved call is listed only when its name points to this many functions or fewer
_MAX_UNRESOLVED_CANDIDATES = 5


@dataclass
class _Symbols:
    functions: Dict[str, Function] = field(default_factory=dict)
    # (file, line of the name, column of the name) > function id, class id
    function_at: Dict[Tuple[str, int], List[str]] = field(default_factory=dict)
    class_at: Dict[Tuple[str, int], str] = field(default_factory=dict)
    positions: Dict[str, Dict] = field(default_factory=dict)        # function or class id > LSP position of name
    spans: Dict[str, List[Tuple[int, int, str]]] = field(default_factory=dict)  # file > (first, last, function id)
    variables: set = field(default_factory=set)                    # ids the call hierarchy cannot start from


def _is_source(file: str, is_reading_tests: bool = False) -> bool:
    if GENERATED_FILE.search(file):
        return False
    return is_reading_tests or not _TEST_DIRS & set(file.split('/')[:-1])


def find_dart(repo: Path) -> Optional[str]:
    """Never an executable that lives inside the repository being reviewed"""
    root = flutter_root()
    bundled = shutil.which(str(root / 'bin' / 'dart')) if root else None
    # FLUTTER_ROOT is an explicit choice: its Dart wins over the one on PATH
    found = bundled if bundled and os.environ.get('FLUTTER_ROOT') else shutil.which('dart') or bundled
    return found if found and not is_from_repository(found, repo) else None


class _DartGraph:
    def __init__(self, server: DartServer, mirror: Mirror, is_reading_tests: bool = False):
        self.server = server
        self.mirror = mirror
        self.symbols = _Symbols()
        # comments and strings blanked, see dart_source.mask
        self.lines = {}
        for file in (f for f in mirror.files if _is_source(f, is_reading_tests)):
            text = (mirror.root / file).read_text(encoding='utf-8', errors='replace')
            if not _GENERATED_HEADER.search('\n'.join(text.split('\n')[:_HEADER_LINES])):
                self.lines[file] = mask(text).split('\n')
        self.sites = {f: list(call_sites(lines)) for f, lines in self.lines.items()}
        self._overrides: Dict[str, List[str]] = {}
        self._by_name: Dict[str, List[str]] = {}
        self.common_name_calls = 0      # unresolved calls left out, see _MAX_UNRESOLVED_CANDIDATES
        self.parents: Dict[str, List[str]] = {}
        self.class_ids: List[str] = []

    def _document(self, file: str) -> Dict:
        return {'uri': (self.mirror.root / file).as_uri()}

    def _file_of(self, uri: str) -> Optional[str]:
        try:
            # url2pathname drops the `/` before a Windows drive
            return Path(url2pathname(urlparse(uri).path)).resolve().relative_to(self.mirror.root).as_posix()
        except ValueError:
            return None

    def read_symbols(self) -> None:
        for file in self.lines:
            found = self.server.request('textDocument/documentSymbol', {'textDocument': self._document(file)})
            self._add_symbols(file, found or [], '', '')
        self.class_ids = list(self.symbols.class_at.values())
        for function in self.symbols.functions.values():
            self._by_name.setdefault(function.name.split('.')[-1], []).append(function.id)

    def _add_symbols(self, file: str, symbols: List[Dict], owner: str, prefix: str) -> None:
        for symbol in symbols:
            name, kind = symbol['name'], symbol['kind']
            first, last = symbol['range']['start']['line'], symbol['range']['end']['line']
            position = symbol['selectionRange']['start']
            qualified = f'{prefix}{name}'
            if kind in _CLASS_KINDS:
                class_id = f'{file}::{qualified}'
                self.symbols.class_at[(file, position['line'])] = class_id
                self.symbols.positions[class_id] = dict(position, file=file)
                self._add_symbols(file, symbol.get('children', []), class_id, f'{qualified}.')
                continue
            is_variable = kind in _VARIABLE_KINDS and any(first <= s[0] <= last for s in self.sites[file])
            if kind in _FUNCTION_KINDS or is_variable:
                function_id = f'{file}::{qualified}:{position["line"] + 1}'
                self.symbols.functions[function_id] = Function(
                    function_id, name, file, first + 1, last + 1, owner,
                    unit_of(file, self.mirror.repository_packages))
                self.symbols.function_at.setdefault((file, position['line']), []).append(function_id)
                self.symbols.positions[function_id] = dict(position, file=file)
                self.symbols.spans.setdefault(file, []).append((first, last, function_id))
                if is_variable:
                    self.symbols.variables.add(function_id)
            self._add_symbols(file, symbol.get('children', []), owner, f'{qualified}.')

    def _position_params(self, symbol_id: str) -> Dict:
        position = self.symbols.positions[symbol_id]
        return {'textDocument': self._document(position['file']),
                'position': {'line': position['line'], 'character': position['character']}}

    def _function_target(self, location: Dict, name: str = '') -> Optional[str]:
        """LSP location (or call hierarchy item) > function id inside the repository"""
        file = self._file_of(location.get('uri') or location.get('targetUri', ''))
        if file is None:
            return None
        span = location.get('selectionRange') or location.get('targetSelectionRange') or location.get('range')
        candidates = self.symbols.function_at.get((file, span['start']['line']), [])
        for function_id in candidates:
            if not name or self.symbols.functions[function_id].name.split('.')[-1] == name.split('.')[-1]:
                return function_id
        return None

    def _with_overrides(self, target: str) -> List[str]:
        """The declaration a call resolves to, plus the methods that may run instead of it"""
        if target not in self._overrides:
            found = [target]
            if self.symbols.functions[target].owner:
                answer = self.server.request('textDocument/implementation', self._position_params(target))
                for location in answer or []:
                    override = self._function_target(location)
                    if override and override not in found:
                        found.append(override)
            self._overrides[target] = found
        return self._overrides[target]

    def _is_a(self, class_id: str, ancestor: str) -> bool:
        # visited: broken code can declare a cycle (A extends B, B extends A)
        seen, queue = {class_id}, [class_id]
        while queue:
            current = queue.pop()
            if current == ancestor:
                return True
            fresh = [p for p in self.parents.get(current, []) if p not in seen]
            seen.update(fresh)
            queue.extend(fresh)
        return False

    def _candidates(self, caller: str, target: str, file: str, line: int, column: int) -> List[str]:
        """The resolved method, plus the overrides this particular call can actually reach"""
        masked = self.lines[file][line]
        # super.x() runs exactly the parent method it resolves to
        if is_super_call(masked, column):
            return [target]
        found = self._with_overrides(target)
        caller_class = self.symbols.functions[caller].owner
        owner = self.symbols.functions[target].owner
        if len(found) == 1 or not (caller_class and owner and is_on_this(masked, column)
                                   and self._is_a(caller_class, owner)):
            return found
        # on `this`: only overrides inherited by a class that is the caller's class or below it
        possible = [c for c in self.class_ids if self._is_a(c, caller_class)]
        return [f for f in found
                if f == target or any(self._is_a(c, self.symbols.functions[f].owner) for c in possible)]

    def raw_calls(self) -> List[RawCall]:
        calls: List[RawCall] = []
        covered: Dict[str, Dict[int, List[Tuple[int, int]]]] = {}
        by_file: Dict[str, List[Function]] = {}
        for function in self.symbols.functions.values():
            by_file.setdefault(function.file, []).append(function)
        for file, sites in self.sites.items():
            with self.server.opened(self.mirror.root / file):
                for function in by_file.get(file, []):
                    if function.id not in self.symbols.variables:
                        self._from_hierarchy(function.id, function, calls, covered)
                self._from_sites(file, sites, covered.get(file, {}), calls)
        return calls

    def _from_hierarchy(self, caller: str, function: Function, calls: List[RawCall], covered: Dict) -> None:
        for item in self.server.request('textDocument/prepareCallHierarchy', self._position_params(caller)) or []:
            for outgoing in self.server.request('callHierarchy/outgoingCalls', {'item': item}) or []:
                target = self._function_target(outgoing['to'], outgoing['to']['name'])
                for span in outgoing['fromRanges']:
                    line, column = span['start']['line'], span['start']['character']
                    covered.setdefault(function.file, {}).setdefault(line, []).append(
                        (column, span['end']['character']))
                    if target and is_code(self.lines[function.file][line], column):
                        calls.append(RawCall(caller, self.symbols.functions[target].name, function.file, line + 1,
                                             self._candidates(caller, target, function.file, line, column)))

    def _enclosing(self, file: str, line: int) -> Optional[str]:
        around = [s for s in self.symbols.spans.get(file, []) if s[0] <= line <= s[1]]
        return min(around, key=lambda s: s[1] - s[0])[2] if around else None

    def _from_sites(self, file: str, sites: List, covered: Dict, calls: List[RawCall]) -> None:
        """Call-looking places the hierarchy did not report"""
        for line, column, name in sites:
            caller = self._enclosing(file, line)
            # only names that exist in the repository can produce an edge
            if not caller or name not in self._by_name:
                continue
            if any(start <= column < end for start, end in covered.get(line, [])):
                continue
            position = {'textDocument': self._document(file), 'position': {'line': line, 'character': column}}
            answer = self.server.request('textDocument/definition', position)
            locations = answer if isinstance(answer, list) else [answer] if answer else []
            if not locations:
                # super.x() runs the parent's method, never another repository function of the same name
                if not is_super_call(self.lines[file][line], column):
                    self._add_unresolved(RawCall(caller, name, file, line + 1, self._by_name[name], receiver=''), calls)
                continue
            target = self._function_target(locations[0], name)
            is_declaration = target and self.symbols.positions[target]['file'] == file \
                and self.symbols.positions[target]['line'] == line
            if target and not is_declaration:
                candidates = self._candidates(caller, target, file, line, column)
                calls.append(RawCall(caller, name, file, line + 1, candidates))

    def _add_unresolved(self, call: RawCall, calls: List[RawCall]) -> None:
        if len(call.candidates) > _MAX_UNRESOLVED_CANDIDATES:
            self.common_name_calls += 1
        else:
            calls.append(call)

    def read_parents(self) -> None:
        """class id > ids of its direct base classes, mixins and interfaces (inside the repository)"""
        found: Dict[str, List[str]] = {}
        for (file, _), class_id in self.symbols.class_at.items():
            items = self.server.request('textDocument/prepareTypeHierarchy', self._position_params(class_id))
            for item in items or []:
                for parent in self.server.request('typeHierarchy/supertypes', {'item': item}) or []:
                    parent_file = self._file_of(parent['uri'])
                    key = (parent_file, parent['selectionRange']['start']['line'])
                    if key in self.symbols.class_at:
                        found.setdefault(class_id, []).append(self.symbols.class_at[key])
        self.parents = found


def _coverage_notes(mirror: Mirror, engine: str) -> List[str]:
    notes = []
    if version_key(mirror.required_dart) > version_key(engine):
        notes.append(f'This repository needs Dart {mirror.required_dart} but {engine} was used: files with newer '
                     'syntax are only partly traced. Point FLUTTER_ROOT at a newer SDK.')
    if mirror.needs_flutter and not mirror.has_flutter_sdk:
        notes.append('No Flutter SDK on this computer: calls through Flutter types were not resolved.')
    if mirror.missing_packages:
        shown = ', '.join(mirror.missing_packages[:5])
        notes.append(f'{len(mirror.missing_packages)} packages are not on this computer ({shown}, ...): '
                     'calls through their types were not resolved.')
    return notes


def _version(dart: str) -> str:
    output = subprocess.run([dart, '--version'], capture_output=True, text=True, timeout=60)
    found = re.search(r'version: (\S+)', output.stdout + output.stderr)
    return f'dart {found[1]}' if found else 'dart'


def build_call_graph(repo_dir: Path, fetch_packages: bool = False, is_reading_tests: bool = False) -> CallGraph:
    """Always returns a graph; what could not be traced is listed in `not_checked`.
    `fetch_packages`: the user allows downloading the locked package sources from pub.dev (dart_fetch)."""
    repo = Path(repo_dir).resolve()
    dart = find_dart(repo)
    if not dart:
        return CallGraph('dart', 'dart', not_checked=['No Dart SDK found: calls were not traced.'])
    graph = CallGraph(_version(dart), 'dart')
    with tempfile.TemporaryDirectory(prefix='procodewave-dart-') as folder:
        server = None
        try:
            work = Path(folder).resolve()
            (work / 'source').mkdir()
            cache = get_procodewave_home() / 'pub' if fetch_packages else None
            mirror = build_mirror(repo, work / 'source', cache)
            graph.not_checked.extend(_coverage_notes(mirror, graph.engine))
            # the cache goes away with the folder instead of growing the user's ~/.dartServer
            server = DartServer(dart, mirror.root, work / 'cache')
            server.wait_until_analyzed()
            builder = _DartGraph(server, mirror, is_reading_tests)
            builder.read_symbols()
            builder.read_parents()
            graph.parents = builder.parents
            raw_calls = builder.raw_calls()
            graph.functions = builder.symbols.functions
            graph.calls = link_calls(raw_calls, graph.functions, builder.parents,
                                     unit_dependencies(mirror.repository_packages))
            if builder.common_name_calls:
                graph.not_checked.append(f'{builder.common_name_calls} unresolved calls with a name shared by many '
                                         'functions are not listed.')
        except (DartServerError, OSError) as error:
            graph.not_checked.append(f'Calls were not traced: {error}')
        except Exception as error:  # a surprising repository or answer must not end the whole review
            graph.not_checked.append(f'Calls were not traced: {type(error).__name__}: {error}')
        finally:
            if server:
                server.close()
    return graph
