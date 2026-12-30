"""Common call graph result: engines fill it, languages read it, only certain calls count (see CALL_FORMAT.md)"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

# bump when a field changes meaning (cached graphs are rebuilt)
FORMAT_VERSION = 1

CERTAIN = 'certain'
UNCERTAIN = 'uncertain'

# why a call is uncertain
UNKNOWN_RECEIVER = 'unknown-receiver-type'
UNRELATED_CANDIDATES = 'unrelated-candidates'


@dataclass
class Function:
    id: str          # unique inside one graph (the engine's full name)
    name: str        # short name as written
    file: str        # repository relative, forward slashes
    line: int        # first line of the definition
    end_line: int
    owner: str = ''  # full name of the class that declares it, '' for a top level function


@dataclass
class RawCall:
    """A call as the engine saw it, before judging"""
    caller: str                    # Function.id
    name: str
    file: str
    line: int
    candidates: List[str]          # Function.id of every definition inside the repository it may reach
    receiver: Optional[str] = None  # None: no receiver; '': receiver of unknown type; else its type


@dataclass
class Call:
    caller: str
    callee: str
    file: str
    line: int
    certainty: str = CERTAIN
    reason: str = ''


@dataclass
class EntryPoint:
    function: str    # Function.id
    kind: str        # http-route, cli, activity, composable, widget, ...
    label: str = ''  # what a person recognizes: "POST /pay", "MainActivity"


@dataclass
class CallGraph:
    engine: str                  # "joern 4.0.722", "dart 3.10"
    language: str
    functions: Dict[str, Function] = field(default_factory=dict)
    calls: List[Call] = field(default_factory=list)
    entry_points: List[EntryPoint] = field(default_factory=list)
    not_checked: List[str] = field(default_factory=list)  # shown in the report: what tracing did not cover

    def functions_at(self, file: str, lines: Iterable[int]) -> List[Function]:
        """Changed lines > the innermost functions that contain them"""
        found: Dict[str, Function] = {}
        for line in lines:
            around = [f for f in self.functions.values() if f.file == file and f.line <= line <= f.end_line]
            if around:
                innermost = min(around, key=lambda f: (f.end_line - f.line, f.name.startswith('<')))  # a file-level block loses a tie
                found[innermost.id] = innermost
        return list(found.values())

    def callers_of(self, function: str, depth: int = 1) -> List[Tuple[int, Call]]:
        """(steps away, call) for certain calls that lead to the function, nearest first"""
        return self._walk(function, depth, 'callee', 'caller')

    def callees_of(self, function: str, depth: int = 1) -> List[Tuple[int, Call]]:
        return self._walk(function, depth, 'caller', 'callee')

    def uncertain_callers_of(self, function: str) -> List[Call]:
        """Shown separately; never evidence for a finding or a path to an entry point"""
        return [c for c in self.calls if c.callee == function and c.certainty != CERTAIN]

    def entry_points_reaching(self, function: str, depth: int = 5) -> List[EntryPoint]:
        reached = {function} | {call.caller for _, call in self.callers_of(function, depth)}
        return [entry for entry in self.entry_points if entry.function in reached]

    def _walk(self, start: str, depth: int, match: str, follow: str) -> List[Tuple[int, Call]]:
        links: Dict[str, List[Call]] = {}
        for call in self.calls:
            if call.certainty == CERTAIN:
                links.setdefault(getattr(call, match), []).append(call)
        seen, frontier, found = {start}, [start], []
        for step in range(1, depth + 1):
            following: List[str] = []
            for function in frontier:
                for call in links.get(function, []):
                    found.append((step, call))
                    neighbor = getattr(call, follow)
                    if neighbor not in seen:
                        seen.add(neighbor)
                        following.append(neighbor)
            frontier = following
        return found

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data['format_version'] = FORMAT_VERSION
        data['functions'] = list(data['functions'].values())
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Optional['CallGraph']:
        """None for a graph written in another format version"""
        if data.get('format_version') != FORMAT_VERSION:
            return None
        return cls(engine=data['engine'], language=data['language'],
                   functions={f['id']: Function(**f) for f in data['functions']},
                   calls=[Call(**c) for c in data['calls']],
                   entry_points=[EntryPoint(**e) for e in data['entry_points']],
                   not_checked=list(data.get('not_checked', [])))


def _ancestors(owner: str, parents: Dict[str, List[str]]) -> Set[str]:
    seen: Set[str] = set()
    queue = [owner]
    while queue:
        for parent in parents.get(queue.pop(), []):
            if parent not in seen:
                seen.add(parent)
                queue.append(parent)
    return seen


def _is_one_family(candidates: List[Function], parents: Dict[str, List[str]]) -> bool:
    """One declaration and its overrides: some candidate's class is above all the other classes"""
    if len(candidates) == 1:
        return True
    owners = [f.owner for f in candidates]
    if not all(owners) or len(set(owners)) != len(owners):
        return False
    return any(all(other == base or base in _ancestors(other, parents) for other in owners) for base in owners)


def link_calls(raw_calls: Iterable[RawCall], functions: Dict[str, Function],
               parents: Optional[Dict[str, List[str]]] = None) -> List[Call]:
    """Raw calls > calls with certainty. `parents`: class full name > its direct base classes and interfaces"""
    calls: List[Call] = []
    for raw in raw_calls:
        candidates = [functions[i] for i in dict.fromkeys(raw.candidates) if i in functions]
        # engines report a definition line as a call of itself
        candidates = [f for f in candidates if not (f.id == raw.caller and f.file == raw.file and f.line == raw.line)]
        if not candidates:
            continue
        reason = ''
        if raw.receiver == '':
            reason = UNKNOWN_RECEIVER  # also with a single candidate: it may be a library type
        elif not _is_one_family(candidates, parents or {}):
            reason = UNRELATED_CANDIDATES
        calls.extend(Call(raw.caller, f.id, raw.file, raw.line, UNCERTAIN if reason else CERTAIN, reason)
                     for f in candidates)
    return calls
