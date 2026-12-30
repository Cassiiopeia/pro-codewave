"""Blocking work reached from a UI callback through calls in other files. Needs the call graph; silent when unsure"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from procodewave.core.callgraph import CERTAIN, UNCERTAIN, CallGraph, Function
from procodewave.i18n import N_

from .entry_points import find_entry_points
from .project import Project
from .source import Source, runs_in_place

# entry kinds whose framework callbacks run on the main thread
_MAIN_KINDS = {'activity', 'fragment', 'receiver', 'composable', 'service'}
_BACKGROUND_CALLBACKS = {'onHandleIntent', 'onMessageReceived', 'onNewToken'}
_NETWORK = re.compile(r'\bnewCall\s*\([^\n]*\)\s*\.execute\s*\(|\.openStream\s*\(|'
                      r'\bopenConnection\s*\(\s*\)[^\n]*\.(?:inputStream|getInputStream)')
_RUN_BLOCKING = re.compile(r'\brunBlocking\b\s*[({<]')
_DAO_QUERY = {'Query', 'Insert', 'Update', 'Delete', 'Upsert', 'RawQuery', 'Transaction'}
# return types that make Room do the work later
_DEFERRED_RESULT = re.compile(r':\s*(?:Flow|LiveData|Single|Maybe|Completable|Observable|Flowable|PagingSource|DataSource|ListenableFuture)\b')
_MAXIMUM_DEPTH = 5
_CHAIN_MESSAGE = N_('{entry} runs on the main thread and reaches {work} through {path}: the screen freezes while it '
                    'waits. Move the call off the main thread')
_ONE_OF_MESSAGE = N_('{entry} runs on the main thread and can reach {work} through {path}: if that implementation runs, '
                     'the screen freezes while it waits. Move the call off the main thread')


@dataclass
class Chain:
    message: str
    values: dict
    places: List[Tuple[str, int]]  # (file, line) of every step, the entry first


def _declaration(source: Source, function: Function) -> str:
    """The lines that declare a function: annotations above it up to the end of its signature"""
    rows = source.code.split('\n')
    first = function.line - 1
    while first > 0 and rows[first - 1].strip().startswith('@'):
        first -= 1
    return '\n'.join(rows[first:min(function.line + 4, len(rows))]).split('{')[0]


def _offset(source: Source, line: int, name: str) -> int:
    rows = source.code.split('\n')
    start = sum(len(row) + 1 for row in rows[:line - 1])
    found = re.search(r'\b%s\b' % re.escape(name), rows[line - 1]) if 0 < line <= len(rows) else None
    return start + found.start() if found else -1


def _is_reference(source: Source, line: int, name: str) -> bool:
    """`::name` hands the function over: whoever receives it decides when and on which thread it runs"""
    rows = source.code.split('\n')
    return 0 < line <= len(rows) and bool(re.search(r'::\s*%s\b' % re.escape(name), rows[line - 1]))


def _runs_in_place(source: Source, offset: int) -> bool:
    """True when nothing between the position and its function can move it to another thread or time"""
    if offset < 0:
        return False
    for block in reversed(source.around(offset)):
        if block.kind != 'lambda':
            return block.kind == 'fun'
        if not runs_in_place(block.header):
            return False
    return False


class _Work:
    """What a function does that blocks, if anything"""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.allows_main_queries = any('allowMainThreadQueries' in s.code for s in project.sources.values())

    def of(self, function: Function) -> Optional[Tuple[str, int]]:
        source = self.project.sources.get(function.file)
        if not source:
            return None
        declaration = _declaration(source, function)
        if re.search(r'\bsuspend\b', declaration):
            return None
        annotations = set(re.findall(r'@(\w+)', declaration))
        owner = function.owner.split('.')[-1]
        is_dao = bool(re.search(r'@Dao\b[\s\S]{0,200}?\b(?:interface|class)\s+%s\b' % re.escape(owner or '\0'), source.code))
        if is_dao and annotations & _DAO_QUERY and not _DEFERRED_RESULT.search(declaration):
            return None if self.allows_main_queries else (N_('a Room query'), function.line)
        rows = source.code.split('\n')[function.line - 1:function.end_line]
        for number, row in enumerate(rows, function.line):
            for pattern, what in ((_NETWORK, N_('a network request')), (_RUN_BLOCKING, 'runBlocking')):
                found = pattern.search(row)
                if found and _runs_in_place(source, _offset(source, number, found.group(0).split('(')[0].strip(' .<{'))):
                    return what, number
        return None


def blocking_chains(graph: CallGraph, project: Project) -> List[Chain]:
    work = _Work(project)
    steps: Dict[str, list] = {}
    for call in graph.calls:
        # one_of: one of a closed set of targets runs; followed, and the finding says so
        if call.certainty != UNCERTAIN:
            steps.setdefault(call.caller, []).append(call)
    chains: List[Chain] = []
    for entry in find_entry_points(graph, project):
        start = graph.functions[entry.function]
        if entry.kind not in _MAIN_KINDS or start.name in _BACKGROUND_CALLBACKS:
            continue
        if re.search(r'\bsuspend\b', _declaration(project.sources[start.file], start)):
            continue
        queue: List[Tuple[Function, List[Tuple[str, int]], List[str], bool]] = [(start, [], [], False)]
        seen = {start.id}
        while queue:
            function, places, names, is_one_of = queue.pop(0)
            found = work.of(function) if names else None
            if found:
                label = entry.label
                chains.append(Chain(_ONE_OF_MESSAGE if is_one_of else _CHAIN_MESSAGE, {'entry': label, 'work': found[0], 'path': ' > '.join(names)},
                                    places + [(function.file, found[1])]))
                break
            if len(names) >= _MAXIMUM_DEPTH:
                continue
            source = project.sources.get(function.file)
            for call in steps.get(function.id, []):
                target = graph.functions.get(call.callee)
                # targets outside the reviewed Kotlin files (tests, generated) are not followed
                target_source = project.sources.get(target.file) if target else None
                if not target_source or target.id in seen or not source \
                        or _is_reference(source, call.line, target.name) \
                        or not _runs_in_place(source, _offset(source, call.line, target.name)) \
                        or re.search(r'\bsuspend\b', _declaration(target_source, target)):
                    continue
                seen.add(target.id)
                queue.append((target, places + [(call.file, call.line)],
                              names + ['{}.{}'.format(target.owner.split('.')[-1] or target.file.split('/')[-1], target.name)],
                              is_one_of or call.certainty != CERTAIN))
    return chains
