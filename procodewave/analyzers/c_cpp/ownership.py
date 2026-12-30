"""Who frees a pointer, followed across functions and files through certain calls

Silent whenever the path is not plain: a condition around the free, the call or the use, a reassignment, a jump
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from procodewave.core.callgraph import CERTAIN, CallGraph, Function

from .source import Source, Statement, calls_in, parameter_names

_ALLOCATORS = {'malloc', 'calloc', 'strdup', 'strndup'}
_JUMP = re.compile(r'^(?:return\b|break\b|continue\b|goto\b|throw\b|(?:exit|abort|_exit)\s*\()')
_NOT_OWNING = {'malloc', 'calloc', 'memset', 'memcpy', 'memmove', 'strcpy', 'strncpy', 'snprintf', 'sprintf', 'sizeof', 'strlen', 'strcmp',
               'strncmp', 'printf', 'fprintf', 'assert', 'if', 'while', 'for', 'switch', 'return', 'fread', 'fgets'}


@dataclass
class Hit:
    rule_id: str
    file: str
    line: int
    values: Dict[str, str]
    places: List[Tuple[str, int]]    # every line the finding stands on


class Program:
    def __init__(self, graph: CallGraph, source: Source):
        self.graph = graph
        self.source = source
        self.certain: Dict[Tuple[str, str, int], List[str]] = {}
        for call in graph.calls:
            if call.certainty == CERTAIN:
                name = graph.functions[call.callee].name
                self.certain.setdefault((call.caller, name, call.line), []).append(call.callee)
        self._bodies: Dict[str, List[Statement]] = {}

    def body(self, function: Function) -> List[Statement]:
        if function.id not in self._bodies:
            self._bodies[function.id] = self.source.statements(function.file, function.line, function.end_line)
        return self._bodies[function.id]

    def callee(self, caller: Function, name: str, line: int) -> Optional[Function]:
        found = self.certain.get((caller.id, name, line))
        return self.graph.functions[found[0]] if found and len(set(found)) == 1 else None

    def freeing_parameters(self) -> Dict[str, Set[int]]:
        """Function id > positions of parameters it frees on every path (directly or through another function)"""
        frees: Dict[str, Set[int]] = {}
        for _ in range(4):   # chains of up to four functions
            for function in self.graph.functions.values():
                names = parameter_names(self.source, function.file, function.line, function.end_line)
                for statement in self.body(function):
                    if statement.depth == 1 and (_JUMP.match(statement.text) or statement.text.startswith('#')
                                                 or re.match(r'(?:if|switch)\b.*\b(?:return|goto)\b', statement.text)):
                        break
                    if statement.depth > 1 and re.search(r'\b(?:return|goto)\b', statement.text):
                        break
                    if statement.depth != 1 or statement.is_guarded:
                        continue
                    for position, name in self._freed(function, statement, frees):
                        if name in names and not self._is_assigned_before(function, name, statement):
                            frees.setdefault(function.id, set()).add(names.index(name))
        return frees

    def _is_assigned_before(self, function: Function, name: str, end: Statement) -> bool:
        for statement in self.body(function):
            if statement is end:
                return False
            if _is_assigned(name, statement.text):
                return True
        return False

    def _freed(self, function: Function, statement: Statement, frees: Dict[str, Set[int]]):
        """(position, identifier) for every pointer this statement certainly frees"""
        deleted = re.match(r'delete\s*(?:\[\s*\])?\s*([A-Za-z_]\w*)\s*;', statement.text)
        if deleted:
            yield 0, deleted.group(1)
        whole = re.match(r'(?:\(void\)\s*)?([A-Za-z_]\w*)\s*\(.*\)\s*;$', statement.text)
        if not whole:
            return
        name, args = next(calls_in(statement.text[statement.text.index(whole.group(1)):]))
        positions = {0} if name == 'free' else frees.get(
            getattr(self.callee(function, name, statement.line), 'id', ''), set())
        for position in positions:
            if position < len(args) and re.fullmatch(r'[A-Za-z_]\w*', args[position]):
                yield position, args[position]


def _is_assigned(name: str, text: str) -> bool:
    name = re.escape(name)
    return bool(re.search(rf'(?<![.>\w]){name}\s*=(?!=)|&\s*{name}\b(?!\s*(?:->|\[|\.))', text))


def _is_dereferenced(name: str, text: str) -> bool:
    name = re.escape(name)
    return bool(re.search(rf'(?<![.>\w]){name}\s*(?:->|\[)|(?:^|[(,=!]|\breturn\b)\s*\*\s*{name}\b', text))


def use_after_free(program: Program) -> List[Hit]:
    frees = program.freeing_parameters()
    hits: List[Hit] = []
    for function in program.graph.functions.values():
        body = program.body(function)
        for index, statement in enumerate(body):
            if statement.is_guarded or statement.text.startswith('#'):
                continue
            for _, pointer in program._freed(function, statement, frees):
                name = statement.text.split('(')[0].replace('(void)', '').strip()
                freer = program.callee(function, name, statement.line)
                if not freer:     # `free` in the same function is cppcheck's job
                    continue
                use = _first_use(body[index + 1:], statement.depth, pointer)
                if use:
                    hits.append(Hit('c.use-after-free-through-call', function.file, use.line,
                                    {'name': pointer, 'function': freer.name, 'place': f'{freer.file}:{freer.line}'},
                                    [(function.file, use.line), (function.file, statement.line)]))
    return hits


def _first_use(following: List[Statement], depth: int, pointer: str) -> Optional[Statement]:
    """The first dereference or second free before anything that could end the freed pointer's life"""
    for statement in following:
        if statement.depth < depth or statement.text.startswith('#') or _is_assigned(pointer, statement.text):
            return None
        is_freed_again = re.match(rf'(?:free\s*\(\s*{pointer}\s*\)|delete\s*(?:\[\s*\])?\s*{pointer})\s*;', statement.text)
        if statement.depth == depth and (_is_dereferenced(pointer, statement.text) or is_freed_again):
            return statement
        if re.search(r'\b(?:return|break|continue|goto|throw)\b|\b(?:exit|abort)\s*\(', statement.text):
            return None
        # handed bare to a call: a macro may give the name a new value there
        if any(re.fullmatch(pointer, a) for _, args in calls_in(statement.text) for a in args):
            return None
    return None


def _allocating_functions(program: Program) -> Set[str]:
    """Functions whose only non-null result is memory they allocated and kept nowhere else"""
    allocating: Set[str] = set()
    for _ in range(4):
        for function in program.graph.functions.values():
            body = program.body(function)
            returns = [m.group(1).strip() for s in body for m in re.finditer(r'\breturn\b([^;]*);', s.text)]
            values = [r for r in returns if r not in ('NULL', 'nullptr', '0', '(NULL)')]
            if values and all(_is_fresh(program, function, value, allocating) for value in values):
                allocating.add(function.id)
    return allocating


def _allocation(program: Program, function: Function, text: str, line: int, allocating: Set[str]) -> str:
    """Name of the allocating function `text` calls first, '' when it is not one"""
    found = re.match(r'(?:\([^()]*\*\s*\)\s*)?([A-Za-z_]\w*)\s*\(', text.strip())
    if not found:
        return ''
    name = found.group(1)
    callee = program.callee(function, name, line)
    return name if (name in _ALLOCATORS and not callee) or (callee and callee.id in allocating) else ''


def _is_fresh(program: Program, function: Function, value: str, allocating: Set[str]) -> bool:
    body = program.body(function)
    direct = next((s for s in body if re.search(rf'\breturn\s+{re.escape(value)}\s*;', s.text)), None)
    if direct and _allocation(program, function, value, direct.line, allocating):
        return True
    if not re.fullmatch(r'[A-Za-z_]\w*', value):
        return False
    assigned = [(s, m.group(1)) for s in body for m in re.finditer(rf'(?<![.>\w]){value}\s*=(?!=)\s*([^;]*)', s.text)]
    sources = [(s, v) for s, v in assigned if v.strip() not in ('NULL', 'nullptr', '0')]
    return bool(sources) and all(_allocation(program, function, v, s.line, allocating) for s, v in sources) \
        and not _is_kept(value, [s for s in body if not re.search(rf'\breturn\s+{value}\s*;', s.text)])


def _is_kept(name: str, statements: List[Statement]) -> bool:
    """Whether the pointer goes anywhere another owner could free it"""
    escaped = re.escape(name)
    for statement in statements:
        text = statement.text
        # the address of a part (an embedded list node) is enough to own the whole
        if re.search(rf'(?<![&\w])&\s*\(?\s*{escaped}\b', text):
            return True
        if re.search(rf'[=&{{:?]\s*(?:\([^()]*\))?\s*{escaped}\s*(?:[;,}}?:+\-]|$)|<<\s*{escaped}\b|\breturn\b[^;]*(?<![.>\w]){escaped}\b(?!\s*(?:->|\[))', text):
            return True
        for function_name, args in calls_in(text):
            if function_name not in _NOT_OWNING and any(
                    re.search(rf'(?<![.>\w]){escaped}\b(?!\s*(?:->|\[|==|!=))', a) for a in args):
                return True
    return False


def leaked_allocations(program: Program) -> List[Hit]:
    allocating = _allocating_functions(program)
    hits: List[Hit] = []
    for function in program.graph.functions.values():
        body = program.body(function)
        for statement in body:
            declared = re.match(r'(?:(?:const|struct|unsigned|static)\s+)*[A-Za-z_]\w*(?:\s*\*+\s*|\s+)'
                                r'([A-Za-z_]\w*)\s*=\s*(.*);$', statement.text)
            if not declared or '*' not in statement.text.split('=')[0] or statement.text.startswith('static'):
                continue
            name, value = declared.groups()
            called = _allocation(program, function, value, statement.line, allocating)
            maker = program.callee(function, called, statement.line) if called else None
            # an allocator called in the same function is cppcheck's job
            if not maker or _is_kept(name, [s for s in body if s is not statement]):
                continue
            hits.append(Hit('c.leak-of-returned-allocation', function.file, statement.line,
                            {'name': name, 'function': maker.name, 'place': f'{maker.file}:{maker.line}'},
                            [(function.file, statement.line)]))
    return hits
