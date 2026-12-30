"""A new coroutine scope that nothing cancels, reported only where that hurts"""
from __future__ import annotations

import re
from typing import Iterator, List, Optional

from procodewave.i18n import N_

from .hit import Hit, make_hit
from .project import Project
from .source import Block, Source

# components whose lifecycle ends while the process keeps running
_LIFECYCLE_KINDS = {'activity', 'fragment', 'viewmodel', 'service'}
_UNSCOPED = re.compile(r'\b(GlobalScope|CoroutineScope\s*\((?:[^()]|\([^()]*\))*\))\s*\.\s*(?:launch|async)\b')
# views and fragment accessors that fail once the screen is destroyed
_USES_SCREEN = re.compile(r'\b(?:requireView\s*\(|requireContext\s*\(|requireActivity\s*\(|findViewById\b|(?<!\?\.)binding\.)')
# `.collect {` is the Flow form; Java streams pass a collector in parentheses
_COLLECTS = re.compile(r'\.collect(?:Latest)?\s*\{')
_FINITE_FLOW = re.compile(r'\b(?:take|takeWhile|first|firstOrNull|flowOf|asFlow|transformWhile|timeout|withTimeout\w*)\b')
_ENDLESS_LOOP = re.compile(r'\bwhile\s*\(\s*(?:true|isActive)\s*\)\s*\{')
_LEAVES_LOOP = re.compile(r'\b(?:break|return|throw)\b')
# what may stand between `launch`/`async` and its block
_LAUNCH_BLOCK = re.compile(r'\s*(?:\((?:[^()]|\([^()]*\))*\))?\s*\{')
_RETURNS_VALUE = re.compile(r'\b(?:map\w*|flatMap\w*|associate\w*|run|let|with|lazy|buildList|async)\b')

_RESTART_MESSAGE = N_('Nothing cancels this coroutine: each time the {kind} runs again another copy starts and the old '
                      'one goes on. Launch in the scope that LaunchedEffect or rememberCoroutineScope gives you')
_USES_SCREEN_MESSAGE = N_('Nothing cancels this coroutine when the {kind} goes away, and it then uses {use}: it can '
                          'crash or keep the screen in memory. Use a lifecycle scope')
_ENDLESS_MESSAGE = N_('Nothing cancels this coroutine when the {kind} goes away and it never ends by itself, so every '
                      'new {kind} adds one more. Use a lifecycle scope')


def _escapes(project: Project, source: Source, offset: int) -> Optional[str]:
    """What the new scope outlives at this position; None where that is harmless or unclear"""
    lambdas: List[str] = []
    for block in reversed(source.around(offset)):
        if block.kind == 'lambda':
            lambdas.append(block.header.strip().split('\n')[-1])
            if re.match(r'LaunchedEffect\b', lambdas[-1]):
                return 'LaunchedEffect'
        elif block.kind == 'fun' and 'Composable' in block.annotations:
            # in composition itself it starts again on every recomposition; a click handler is fire and forget
            return None if lambdas else 'composable'
    kind = project.component_at(source, offset)
    return kind if kind in _LIFECYCLE_KINDS else None


def _is_dropped(source: Source, offset: int) -> bool:
    """True when the launch is a statement of its own: a kept or passed Job may be cancelled elsewhere"""
    before = source.code[:offset]
    line = before[before.rfind('\n') + 1:].strip()
    if line:
        return line.endswith(('{', ';', '->', ')'))
    previous = before.rstrip()
    return previous.endswith('->') or previous[-1:] not in '=(,+-*/&|?:.<>['


def _launched_body(source: Source, offset: int) -> Optional[Block]:
    """The block given to launch/async, only when nothing is done with the result"""
    opening = _LAUNCH_BLOCK.match(source.code, offset)
    body = next((b for b in source.blocks if opening and b.start == opening.end() - 1), None)
    if not body:
        return None
    after = source.code[body.end + 1:].lstrip()
    if after.startswith(('.', '?.')):
        return None
    around = source.around(body.start)
    # the last line of a block that returns its value hands the Job on
    is_returned = after.startswith('}') and around and _RETURNS_VALUE.search(around[-1].header.strip().split('\n')[-1])
    return None if is_returned else body


def _is_cancelled(source: Source, scope: str) -> bool:
    """A job or scope named in `CoroutineScope(...)` is cancelled somewhere in the file"""
    inside = scope[scope.find('(') + 1:] if '(' in scope else ''
    return any(re.search(r'\b%s\??\.cancel\w*\s*\(' % name, source.code)
               for name in set(re.findall(r'\b[a-z_]\w*', inside)))


def _never_ends(source: Source, body: Block) -> bool:
    code = source.body(body)
    for loop in _ENDLESS_LOOP.finditer(code):
        opening = body.start + 1 + loop.end() - 1
        block = next((b for b in source.blocks if b.start == opening), None)
        if block and not _LEAVES_LOOP.search(source.body(block)):
            return True
    return bool(_COLLECTS.search(code)) and not _FINITE_FLOW.search(code)


def _harm(source: Source, body: Block) -> Optional[tuple]:
    """(message, values) when work that nobody cancels hurts here: it uses the screen, or it never ends"""
    screen = _USES_SCREEN.search(source.body(body))
    if screen:
        return _USES_SCREEN_MESSAGE, {'use': screen.group(0).rstrip('.( ')}
    return (_ENDLESS_MESSAGE, {}) if _never_ends(source, body) else None


def unscoped_coroutine(project: Project, source: Source) -> Iterator[Hit]:
    for match in _UNSCOPED.finditer(source.code):
        kind = _escapes(project, source, match.start())
        if not kind or not _is_dropped(source, match.start()) or _is_cancelled(source, match.group(1)):
            continue
        body = _launched_body(source, match.end())
        if not body:
            continue
        # a new scope in composition or an effect is wrong by itself; elsewhere finishing a save is often intended
        harm = (_RESTART_MESSAGE, {}) if kind in ('LaunchedEffect', 'composable') else _harm(source, body)
        if harm:
            yield make_hit(source, match.start(), 'android.unscoped-coroutine', 'medium', 'defect', harm[0],
                       kind=kind, **harm[1])
