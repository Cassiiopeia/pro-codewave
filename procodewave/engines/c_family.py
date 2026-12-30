"""C and C++ call records before judging: Joern names a C function by its bare name, so one of several bodies wins

Order of choice for a call: a body in the calling file > the only body in the calling folder > every body (one_of)
A choice made that way is dropped when the body exists under a platform `#if` only
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from procodewave.core.callgraph import Function, RawCall
from procodewave.engines.test_folders import staged_path


_DUPLICATE = re.compile(r'<duplicate>\d+')
_NAMESPACE = re.compile(r'\b(?:\w+[.]|\w+::)+')
_VIRTUAL = re.compile(r'\b(?:virtual|override)\b')
# test sources: their overrides are not reached from production code
_TEST_FILE = re.compile(r'(?:^|/)(?:tests?|testing)/|(?:^|/)test_[^/]*$|(?:_test|_unittest)\.\w+$|(?:^|/)test_?util\.\w+$')


_DIRECTIVE = re.compile(r'^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)')
_PLATFORM_MACRO = re.compile(r'\b(?:_?WIN32|_WIN64|_MSC_VER|__MINGW(?:32|64)__|__CYGWIN__|__linux__|__APPLE__|__MACH__|'
                             r'__unix__|__ANDROID__|__FreeBSD__|__OpenBSD__|__NetBSD__|__DragonFly__|__sun|_AIX|'
                             r'__MVS__|__HAIKU__|__QNX__|TARGET_OS_\w+)\b')


def _key(function: Function) -> Tuple[str, str]:
    """Qualified name and parameter types: overloads stay apart, a declaration meets its body"""
    identifier = _DUPLICATE.sub('', function.id)
    qualified, _, signature = identifier.partition(':')
    parameters = signature[signature.find('('):] if '(' in signature else ''
    return qualified, _NAMESPACE.sub('', parameters)


class _Source:
    def __init__(self, root: Path):
        self._root = root
        self._files: Dict[str, List[str]] = {}

    def lines(self, file: str, first: int, last: int) -> str:
        if file not in self._files:
            path = self._root / staged_path(file)
            # split at \n only, as the parser counts: splitlines() also breaks at form feeds and other separators
            text = path.read_bytes().decode('utf-8', errors='replace') if path.is_file() else ''
            self._files[file] = text.replace('\r\n', '\n').split('\n')
        return '\n'.join(self._files[file][max(first - 1, 0):last])


def _platform_branches(file: str, line: int, source: _Source) -> Set[Tuple[str, int]]:
    """Platform `#if` branches around a line, each named by the file and line of its directive"""
    open_blocks: List[Tuple[bool, int]] = []   # (asks for a platform, first line of the current branch)
    for number, text in enumerate(source.lines(file, 1, line).split('\n'), 1):
        found = _DIRECTIVE.match(text)
        if not found:
            continue
        kind, rest = found.groups()
        if kind in ('if', 'ifdef', 'ifndef'):
            open_blocks.append((bool(_PLATFORM_MACRO.search(rest)), number))
        elif kind in ('elif', 'else') and open_blocks:
            open_blocks[-1] = (open_blocks[-1][0] or bool(_PLATFORM_MACRO.search(rest)), number)
        elif kind == 'endif' and open_blocks:
            open_blocks.pop()
    return {(file, number) for is_platform, number in open_blocks if is_platform}


def _place(function: Function) -> Tuple[str, int, str]:
    return function.file, function.line, function.name


def _is_declaration(function: Function, source: _Source) -> bool:
    text = source.lines(function.file, function.line, function.end_line).rstrip()
    return text.endswith(';') and '{' not in text


def _is_scope_call(call: RawCall, source: _Source) -> bool:
    """`ns::name(` or `Class::name(`: a qualified call, not a member call on an object"""
    line = source.lines(call.file, call.line, call.line)
    name = re.escape(call.name)
    return bool(re.search(rf'::\s*{name}\b', line)) and not re.search(rf'(?:\.|->)\s*{name}\b', line)


def _class_name(written_type: str) -> str:
    """Type as the parser writes it (`const ns..Type<T>*`) > `ns.Type`"""
    name = re.sub(r'<.*>|\bconst\b|[*&\s\[\]]', '', written_type)
    return re.sub(r'\.\.+', '.', name)


# c2cpg keeps a header's declaration and drops the body of the same name: a second parse without headers finds it
# an excluded header is still read through #include, so the sources are parsed from a folder that has none
def copy_without_headers(staged_root: Path, target: Path) -> None:
    shutil.copytree(staged_root, target, ignore=shutil.ignore_patterns('*.h', '*.hpp'))


_RECOVERED = '<duplicate>9999'


def merge_recovered_bodies(first: str, sources_only: str) -> str:
    """Export of the full parse + bodies (and their calls) that only the parse without headers has"""
    records = [line.split('\t') for line in first.splitlines()]
    known = {(r[3], r[4]) for r in records if r[0] == 'F'}
    second = [line.split('\t') for line in sources_only.splitlines()]
    missing = {r[1] for r in second if r[0] == 'F' and (r[3], r[4]) not in known and not r[2].startswith('<')}
    added = [['F', r[1] + _RECOVERED, *r[2:]] for r in second if r[0] == 'F' and r[1] in missing]
    # targets are left open: the ids of this parse do not exist in the first one
    added += [['C', r[1] + _RECOVERED, *r[2:6]] for r in second if r[0] == 'C' and r[1] in missing]
    return '\n'.join('\t'.join(r) for r in records + added)


def not_checked(staged_root: Path) -> List[str]:
    """What the parser cannot follow, said in the report"""
    case = re.compile(r'^\s*(?:TEST|TEST_F|TEST_P|TEST_CASE)\s*\(', re.MULTILINE)
    cases = sum(len(case.findall(p.read_text(encoding='utf-8', errors='replace'))) for p in staged_root.rglob('*') if p.is_file())
    notes = ['C/C++: calls through function pointers, template instantiations and code switched off by '
             '#if are not traced',
             'C/C++: in template-heavy code many calls are missed (function templates, and calls on objects '
             'whose type the parser cannot work out)',
             'C/C++: a function defined only under a platform #if is linked even where another platform uses a '
             'macro of the same name']
    if cases:
        notes.append(f'C/C++: {cases} test cases written with a test framework macro are not traced')
    return notes


def _is_member_access(call: RawCall, source: _Source) -> bool:
    line = source.lines(call.file, call.line, call.line)
    return bool(re.search(rf'(?:\.|->)\s*{re.escape(call.name)}\b', line))


def _look_up(call: RawCall, named: Dict[str, List[Function]], source: _Source) -> List[str]:
    """A call the parser left open > functions of that name in the nearest enclosing scope, as C++ looks names up

    `object.name(` needs the object's type; without it the call stays open. `a::name(` must name its scope
    """
    functions = named.get(call.name)
    line = source.lines(call.file, call.line, call.line)
    if not functions or not re.search(rf'\b{re.escape(call.name)}\b', line):
        return []
    if _is_member_access(call, source):
        kind = _class_name(call.receiver or '')
        return [f.id for f in functions if kind and (f.owner == kind or f.owner.endswith('.' + kind))]
    written = re.search(rf'((?:\w+\s*::\s*(?:template\s+)?)+){re.escape(call.name)}\b', line)
    scopes = {f.id: _key(f)[0].rpartition('.')[0] for f in functions}
    if written:
        qualifier = '.'.join(w for w in re.findall(r'\w+', written.group(1)) if w != 'template')
        return [i for i, scope in scopes.items() if scope == qualifier or scope.endswith('.' + qualifier)]
    enclosing = _DUPLICATE.sub('', call.caller).partition(':')[0].split('.')[:-1]
    while True:
        found = [i for i, scope in scopes.items() if scope == '.'.join(enclosing)]
        if found or not enclosing:
            return found
        enclosing.pop()


def _is_pointer_declaration(function: Function, call: RawCall, source: _Source) -> bool:
    """`Type* name;` builds nothing, yet the parser records a call of Type's constructor"""
    if _DUPLICATE.sub('', function.owner).rpartition('.')[2] != function.name:
        return False
    line = source.lines(call.file, call.line, call.line)
    name = re.escape(function.name)
    return bool(re.search(rf'\b{name}\s*[*&]', line)) and not re.search(rf'\b{name}\s*[({{]', line)


def _full_parents(parents: Dict[str, List[str]], owners: Set[str]) -> Dict[str, List[str]]:
    """Base class names as written > the full class name, when exactly one class fits (nearest namespace first)"""
    def resolve(child: str, parent: str) -> str:
        scope = child.split('.')[:-1]
        while scope:
            nearby = '.'.join(scope + [parent])
            if nearby in owners:
                return nearby
            scope.pop()
        matches = [o for o in owners if o == parent or o.endswith('.' + parent)]
        return matches[0] if len(matches) == 1 else parent

    return {child: [resolve(child, p) for p in bases] for child, bases in parents.items()}


def _descendants(parents: Dict[str, List[str]]) -> Dict[str, Set[str]]:
    below: Dict[str, Set[str]] = {}
    for child in parents:
        queue, seen = [child], set()
        while queue:
            for parent in parents.get(queue.pop(), []):
                if parent not in seen:
                    seen.add(parent)
                    queue.append(parent)
                    below.setdefault(parent, set()).add(child)
    return below


def resolve(functions: Dict[str, Function], raw_calls: List[RawCall], parents: Dict[str, List[str]],
            source_root: Path) -> Tuple[List[RawCall], Dict[str, List[str]]]:
    """Candidates of every call widened to all bodies and overrides"""
    source = _Source(source_root)
    groups: Dict[Tuple[str, str], List[Function]] = {}
    for function in functions.values():
        groups.setdefault(_key(function), []).append(function)

    # header declaration <-> body: a body defined outside its class takes the class of the declaration
    declarations: Set[str] = set()
    virtual_keys: Set[Tuple[str, str]] = set()
    classes = {f.owner for f in functions.values() if f.owner} | set(parents)
    for key, group in groups.items():
        prefix = key[0].rpartition('.')[0]
        owner = next((f.owner for f in group if f.owner), prefix if prefix in classes else '')
        for function in group:
            function.owner = function.owner or owner
            if _is_declaration(function, source):
                declarations.add(function.id)
            if _VIRTUAL.search(source.lines(function.file, function.line, function.end_line).split('{')[0]):
                virtual_keys.add(key)

    parents = _full_parents(parents, classes)
    below = _descendants(parents)

    def bodies_of(key: Tuple[str, str], call: RawCall) -> List[Function]:
        call_file = call.file
        group = groups.get(key, [])
        bodies = [f for f in group if f.id not in declarations] or group
        folder = call_file.rpartition('/')[0]
        picked = [f for f in bodies if f.file == call_file]
        if not picked:
            same_folder = [f for f in bodies if f.file.rpartition('/')[0] == folder]
            picked = same_folder if len(same_folder) == 1 else []
        # one body chosen over others, but it is built on a platform the call is not tied to: the others stay possible
        is_one_platform = len(picked) == 1 and len(bodies) > 1 and not (
            _platform_branches(picked[0].file, picked[0].line, source)
            <= _platform_branches(call_file, call.line, source))
        return picked if picked and not is_one_platform else bodies

    named: Dict[str, List[Function]] = {}
    for function in functions.values():
        named.setdefault(function.name, []).append(function)

    for call in raw_calls:
        is_open = not call.candidates
        if call.receiver == '' and (is_open or _is_scope_call(call, source)) and not _is_member_access(call, source):
            call.receiver = None
        if is_open:
            call.candidates = _look_up(call, named, source)
        widened: List[str] = []
        keys: Set[Tuple[str, str]] = set()
        for identifier in call.candidates:
            function = functions.get(identifier)
            if function is None or _is_pointer_declaration(function, call, source):
                continue
            key = _key(function)
            keys.add(key)
            picked = bodies_of(key, call)
            widened.extend(f.id for f in picked)
            # virtual call through a base: every override may run. The parser can drop the base's declaration,
            # so `virtual` or `override` on either side is enough
            if function.owner:
                for child in below.get(function.owner, ()):
                    override = (f'{child}.{function.name}', key[1])
                    if override in groups and (key in virtual_keys or override in virtual_keys):
                        widened.extend(f.id for f in bodies_of(override, call)
                                       if _TEST_FILE.search(call.file) or not _TEST_FILE.search(f.file))
        # one body listed twice by the parser (same place) is one candidate
        places = {(functions[i].file, functions[i].line, functions[i].name): i for i in reversed(widened)}
        call.candidates = [i for i in dict.fromkeys(widened) if places[_place(functions[i])] == i]
        # several bodies of one name and parameters (per platform or build option): one of these runs
        call.is_closed_set = len(keys) == 1 and len({_key(functions[i]) for i in call.candidates}) == 1
    return raw_calls, parents

