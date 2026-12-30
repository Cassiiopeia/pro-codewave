"""Where a Dart / Flutter program is entered: screens, routes, providers, blocs.

Decided from source text (class headers, annotations, route tables) on top of the call graph. A function is
listed only when its base class or annotation says so; names alone are never enough.
"""
import re
from pathlib import Path
from typing import Dict, List, Optional, Set

from procodewave.core.callgraph import CallGraph, EntryPoint, Function
from procodewave.engines.dart_source import mask

_CLASS = re.compile(r'^\s*(?:(?:abstract|base|final|sealed|interface|mixin)\s+)*class\s+(\w+)')
_EXTENDS = re.compile(r'\bextends\s+(?:\w+\.)?(\w+)')
_WIDGET_BASES = frozenset(('StatelessWidget', 'State', 'ConsumerWidget', 'ConsumerState', 'HookWidget',
                           'HookConsumerWidget', 'StatefulHookConsumerWidget'))
_STATE_BASES = frozenset(('State', 'ConsumerState'))
_LIFECYCLE = frozenset(('initState', 'dispose', 'didChangeDependencies', 'didUpdateWidget', 'deactivate', 'reassemble'))
_NOTIFIER_BASES = frozenset(('Notifier', 'AsyncNotifier', 'StreamNotifier', 'AutoDisposeNotifier',
                             'AutoDisposeAsyncNotifier', 'FamilyNotifier', 'FamilyAsyncNotifier'))
_BLOC_BASES = frozenset(('Bloc', 'Cubit', 'HydratedBloc', 'HydratedCubit', 'ReplayBloc', 'ReplayCubit'))
_PROVIDER_VALUE = re.compile(r'=\s*(?:\w*Provider)(?:\.\w+)*\s*(?:<[^=]*>)?\s*\(')
_EVENT_HANDLER = re.compile(r'\bon<\s*([\w.]+)\s*>\s*\(\s*(_?\w+)\s*[,)]')
_GO_ROUTE = re.compile(r'\b(?:GoRoute|TypedGoRoute(?:<\w+>)?)\s*\(')
_PATH_ARGUMENT = re.compile(r"""\bpath:\s*(['"])([^'"\n]*)\1""")
_ROUTE_TABLE = re.compile(r"""(['"])(/[^'"\n]*)\1\s*:\s*\([^)]*\)\s*=>\s*(?:const\s+)?(\w+)\s*\(""")
_BUILT_WIDGET = re.compile(r'\b([A-Z]\w*)\s*\(')


class _Source:
    """One file: original lines for strings, masked lines for structure"""

    def __init__(self, path: Path):
        self.text = path.read_text(encoding='utf-8', errors='replace')
        self.lines = self.text.split('\n')
        self.masked = mask(self.text).split('\n')

    def header(self, function: Function) -> str:
        """Annotations and the signature line(s) of a definition"""
        return ' '.join(self.masked[function.line - 1:min(function.line + 5, function.end_line)])


def _class_bases(sources: Dict[str, _Source]) -> Dict[str, Set[str]]:
    """class name > every base name above it, following classes declared in the repository"""
    direct: Dict[str, Set[str]] = {}
    for source in sources.values():
        for number, line in enumerate(source.masked):
            found = _CLASS.match(line)
            if found:
                header = ' '.join(source.masked[number:number + 4]).split('{')[0]
                base = _EXTENDS.search(header)
                direct.setdefault(found[1], set()).update([base[1]] if base else [])

    def above(name: str, seen: Set[str]) -> Set[str]:
        for base in direct.get(name, ()):
            if base not in seen:
                seen.add(base)
                above(base, seen)
        return seen

    return {name: above(name, set()) for name in direct}


def _class_name(function: Function) -> str:
    return function.owner.split('::')[-1].split('.')[-1].split('<')[0]


def _widget_label(source: _Source, name: str) -> str:
    """`_PayState extends State<PayPage>` > PayPage"""
    found = re.search(rf'\bclass\s+{re.escape(name)}\b[^{{]*?\bextends\s+(?:Consumer)?State<(\w+)', source.text)
    return found[1] if found else name


def _of_class(function: Function, source: _Source, bases: Set[str], handlers: Dict[str, str]) -> Optional[EntryPoint]:
    name, method = _class_name(function), function.name.split('.')[-1]
    if bases & _WIDGET_BASES:
        if method == 'build':
            return EntryPoint(function.id, 'widget', _widget_label(source, name))
        if bases & _STATE_BASES and method in _LIFECYCLE:
            return EntryPoint(function.id, 'lifecycle', f'{_widget_label(source, name)}.{method}')
    is_generated_notifier = any(b.startswith('_$') for b in bases) and '@riverpod' in source.text.lower()
    if method == 'build' and (bases & _NOTIFIER_BASES or is_generated_notifier):
        return EntryPoint(function.id, 'provider', name)
    if bases & _BLOC_BASES:
        if method in handlers:
            return EntryPoint(function.id, 'bloc-event', f'{name} on {handlers[method]}')
        if any(b.endswith('Cubit') for b in bases) and not method.startswith('_') and method != name:
            return EntryPoint(function.id, 'cubit', f'{name}.{method}')
    return None


def _top_level(function: Function, source: _Source) -> Optional[EntryPoint]:
    header = source.header(function)
    if function.name == 'main':
        return EntryPoint(function.id, 'app', 'main')
    if re.search(r'@[Rr]iverpod\b', header) or _PROVIDER_VALUE.search(header):
        return EntryPoint(function.id, 'provider', function.name)
    return None


def _routes(source: _Source) -> Dict[str, str]:
    """widget class name > route path, from go_router entries, route tables and @RoutePage"""
    routes: Dict[str, str] = {}
    masked = '\n'.join(source.masked)
    for found in _ROUTE_TABLE.finditer(source.text):
        routes[found[3]] = found[2]
    for found in _GO_ROUTE.finditer(masked):
        depth, end = 1, found.end()
        while end < len(masked) and depth:
            depth += {'(': 1, ')': -1}.get(masked[end], 0)
            end += 1
        # nested routes have their own entry: stop at the child list
        block = source.text[found.end():end].split('routes:')[0]
        path = _PATH_ARGUMENT.search(block)
        builder = re.search(r'\b(?:pageBuilder|builder)\s*:', block)
        if path and builder:
            for widget in _BUILT_WIDGET.findall(block[builder.end():]):
                routes.setdefault(widget, path[2])
    for number, line in enumerate(source.masked):
        if '@RoutePage' in line:
            following = ' '.join(source.masked[number:number + 4])
            declared = re.search(r'\bclass\s+(\w+)', following)
            if declared:
                routes[declared[1]] = declared[1]
    return routes


def find_entry_points(graph: CallGraph, repo_root: Path) -> List[EntryPoint]:
    root = Path(repo_root)
    sources = {file: _Source(root / file) for file in {f.file for f in graph.functions.values()}}
    bases = _class_bases(sources)
    # route tables often live in files without any traced function
    routes: Dict[str, str] = {}
    handlers: Dict[str, Dict[str, str]] = {}
    for file, source in sources.items():
        routes.update(_routes(source))
        for event, handler in _EVENT_HANDLER.findall('\n'.join(source.masked)):
            handlers.setdefault(file, {})[handler] = event

    found: List[EntryPoint] = []
    for function in graph.functions.values():
        source = sources[function.file]
        if function.owner:
            entry = _of_class(function, source, bases.get(_class_name(function), set()),
                              handlers.get(function.file, {}))
        else:
            entry = _top_level(function, source)
        if not entry:
            continue
        found.append(entry)
        # the screen a route opens: the widget class itself, or the widget of its State
        if entry.kind == 'widget' and entry.label in routes:
            found.append(EntryPoint(function.id, 'route', routes[entry.label]))
    return found
