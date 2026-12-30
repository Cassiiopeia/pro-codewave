"""Android rules that need more than one line of context. A rule stays silent when it is not sure

Severity is 'low' for a rule that has no hand-checked finding on a real public project yet
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, List, Optional

from procodewave.i18n import N_

from .entry_points import CALLBACKS
from .project import Project
from .source import Block, Source


@dataclass
class Hit:
    rule_id: str
    severity: str
    category: str
    file: str
    line: int
    message: str
    values: dict


# components whose lifecycle ends while the process keeps running
_LIFECYCLE_KINDS = {'activity', 'fragment', 'viewmodel', 'service'}
_UNSCOPED = re.compile(r'\b(GlobalScope|CoroutineScope\s*\((?:[^()]|\([^()]*\))*\))\s*\.\s*(?:launch|async)\b')
# views and fragment accessors that fail once the screen is destroyed
_USES_SCREEN = re.compile(r'\b(?:requireView\s*\(|requireContext\s*\(|requireActivity\s*\(|findViewById\b|(?<!\?\.)binding\.)')
_NEVER_ENDS = re.compile(r'\.collect(?:Latest)?\b|\bwhile\s*\(\s*(?:true|isActive)\b')
_FILE_URL_ACCESS = re.compile(r'\b(?:setAllow(Universal|File)AccessFromFileURLs\s*\(\s*true|'
                              r'allow(Universal|File)AccessFromFileURLs\s*=\s*true)\b')
_RUN_BLOCKING = re.compile(r'\brunBlocking\b\s*[({<]')
# lambdas that move work off the calling thread
_OTHER_THREAD = re.compile(r'\b(?:Thread|thread|execute|submit|withContext|launch|async|runOnIoThread|doAsync)\b')
_CLICK = re.compile(r'\b(?:setOnClickListener|setOnLongClickListener|onClick)\b')
_HOLDER = re.compile(r'\b(?:lateinit\s+)?var\s+(\w+)\s*:\s*((?:\w*Activity|Context|Fragment|View|\w+View))\??')
_UI_THIS = r'(?:this(?:@\w+)?|requireActivity\(\)|requireContext\(\)|activity!{0,2})'


_RESTART_MESSAGE = N_('Nothing cancels this coroutine: each time the {kind} runs again another copy starts and the old '
                      'one goes on. Launch in the scope that LaunchedEffect or rememberCoroutineScope gives you')
_USES_SCREEN_MESSAGE = N_('Nothing cancels this coroutine when the {kind} goes away, and it then uses {use}: it can '
                          'crash or keep the screen in memory. Use a lifecycle scope')
_ENDLESS_MESSAGE = N_('Nothing cancels this coroutine when the {kind} goes away and it never ends by itself, so every '
                      'new {kind} adds one more. Use a lifecycle scope')
_ANY_ORIGIN_MESSAGE = N_('A page loaded from a file can read any origin. Keep this off and serve local content '
                         'through WebViewAssetLoader')
_LOCAL_FILES_MESSAGE = N_('A page loaded from a file can read other local files. Keep this off and serve local content '
                          'through WebViewAssetLoader')


def _hit(source: Source, offset: int, rule_id: str, severity: str, category: str, message: str, **values) -> Hit:
    return Hit(rule_id, severity, category, source.path, source.line_of(offset), message, values)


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


def _harm(source: Source, offset: int) -> Optional[tuple]:
    """(message, values) when work that nobody cancels hurts here: it uses the screen, or it never ends"""
    body = next((b for b in source.blocks if b.start >= offset), None)
    if not body:
        return None
    code = source.body(body)
    screen = _USES_SCREEN.search(code)
    if screen:
        return _USES_SCREEN_MESSAGE, {'use': screen.group(0).rstrip('.( ')}
    return (_ENDLESS_MESSAGE, {}) if _NEVER_ENDS.search(code) else None


def unscoped_coroutine(project: Project, source: Source) -> Iterator[Hit]:
    for match in _UNSCOPED.finditer(source.code):
        kind = _escapes(project, source, match.start())
        if not kind:
            continue
        # a kept Job that is cancelled later is under control
        kept = re.search(r'(\w+)\s*=\s*$', source.code[:match.start()])
        if kept and re.search(r'\b%s\??\.cancel\s*\(' % kept.group(1), source.code):
            continue
        # a new scope in composition or an effect is wrong by itself; elsewhere finishing a save is often intended
        harm = (_RESTART_MESSAGE, {}) if kind in ('LaunchedEffect', 'composable') else _harm(source, match.end())
        if harm:
            yield _hit(source, match.start(), 'android.unscoped-coroutine', 'medium', 'defect', harm[0],
                       kind=kind, **harm[1])


def webview_settings(project: Project, source: Source) -> Iterator[Hit]:
    for match in _FILE_URL_ACCESS.finditer(source.code):
        is_universal = (match.group(1) or match.group(2)) == 'Universal'
        yield _hit(source, match.start(), 'android.webview-file-url-access', 'high' if is_universal else 'medium',
                   'security', _ANY_ORIGIN_MESSAGE if is_universal else _LOCAL_FILES_MESSAGE)
    for block in source.blocks:
        if block.kind != 'fun' or block.name != 'onReceivedSslError':
            continue
        body = source.body(block)
        proceed = re.search(r'\bproceed\s*\(\s*\)', body)
        if proceed and not re.search(r'\b(?:if|when|cancel)\b', body):
            yield _hit(source, block.start + 1 + proceed.start(), 'android.webview-ignores-ssl-errors', 'low',
                       'security', N_('Every certificate error is accepted, so anyone on the network can read and change '
                       'this page. Cancel the request instead'))


def _is_on_main_thread(project: Project, source: Source, offset: int) -> Optional[str]:
    """Name of the UI callback that runs this code directly, None when unknown or moved to another thread"""
    for block in reversed(source.around(offset)):
        if block.kind == 'lambda':
            if _OTHER_THREAD.search(block.header.split('\n')[-1]):
                return None
            if _CLICK.search(block.header.split('\n')[-1]):
                return 'onClick'
        elif block.kind == 'fun':
            if 'Composable' in block.annotations:
                return block.name
            kind = project.component_at(source, block.start)
            if kind in ('activity', 'fragment', 'receiver', 'service') and block.name in CALLBACKS[kind] \
                    and block.name not in ('onHandleIntent', 'onMessageReceived', 'onNewToken'):
                return block.name
            return None
    return None


def blocking_on_main_thread(project: Project, source: Source) -> Iterator[Hit]:
    for match in _RUN_BLOCKING.finditer(source.code):
        callback = _is_on_main_thread(project, source, match.start())
        if callback:
            yield _hit(source, match.start(), 'android.run-blocking-on-main-thread', 'medium', 'defect',
                       N_('runBlocking in {callback} stops the main thread until the work ends: the screen freezes and can '
                       'raise "Application not responding". Start a coroutine in a lifecycle scope instead'),
                       callback=callback)


def _ui_caller(project: Project, pattern: str) -> Optional[str]:
    """'file:line' of the first place inside an Activity or Fragment that matches"""
    for source in project.sources.values():
        for match in re.finditer(pattern, source.code):
            if project.component_at(source, match.start()) in ('activity', 'fragment'):
                return '{}:{}'.format(source.path, source.line_of(match.start()))
    return None


def _holders(source: Source) -> Iterator[tuple]:
    """(object or enclosing class name, property match) for properties that live as long as the process"""
    for match in _HOLDER.finditer(source.code):
        blocks = source.around(match.start())
        if not blocks or blocks[-1].kind != 'object':
            continue
        holder = blocks[-1]
        # a companion object is reached through its class
        outer = next((b for b in reversed(blocks[:-1]) if b.kind == 'class'), None)
        name = holder.name if holder.name and holder.name != 'Companion' else (outer.name if outer else '')
        if name:
            yield name, holder, match


def context_leak(project: Project, source: Source) -> Iterator[Hit]:
    for owner, holder, match in _holders(source):
        name, body = match.group(1), source.body(holder)
        if re.search(r'\b%s\s*=\s*null\b' % name, source.code):
            continue
        caller = _ui_caller(project, r'\b%s(?:\.Companion)?\.%s\s*=\s*%s(?![\w.])' % (owner, name, _UI_THIS))
        offset = match.start()
        if not caller:
            for assign in re.finditer(r'(?:\bthis\.|(?<![\w.]))%s\s*=\s*(\w+)\s*(?=\n|$|\})' % name, body):
                position = holder.start + 1 + assign.start()
                function = source.function_at(position)
                if not function or not re.search(r'\b%s\s*:' % assign.group(1), function.header):
                    continue
                # only a leak when a screen actually hands itself in
                caller = _ui_caller(project, r'\b%s(?:\.Companion)?\.%s\s*\(\s*%s\s*[,)]' % (owner, function.name, _UI_THIS))
                offset = position
                if caller:
                    break
        if caller:
            yield _hit(source, offset, 'android.context-leak', 'low', 'defect',
                       N_('{holder}.{name} keeps a {type} for as long as the process lives, and {caller} hands it a '
                       'screen: that screen is never freed. Store applicationContext or clear it'),
                       holder=owner, name=name, type=match.group(2), caller=caller)


_READ_EXTRA_INTENT = re.compile(r'\b(?:val|var)\s+(\w+)\s*(?::\s*Intent\??\s*)?=\s*[^\n]*\bintent\b[^\n]*'
                                r'(?:getParcelableExtra(?:Compat)?\s*(?:<\s*Intent\s*>|\([^\n]*Intent::class))')
_READ_TEXT = re.compile(r'\b(?:val|var)\s+(\w+)\s*(?::\s*String\??\s*)?=\s*[^\n]*\bintent\??\.'
                        r'(?:getStringExtra\s*\(|data\??\.toString\(\)|dataString\b)')
_DIRECT_LOAD = re.compile(r'\bloadUrl\s*\(\s*intent\??\.(?:getStringExtra\s*\(|data\??\.toString\(\)|dataString\b)')


def exported_input(project: Project) -> Iterator[Hit]:
    """An exported component passes what another app sent straight to a dangerous call"""
    seen = set()
    for component in project.components:
        found = None if component.has_permission else project.find_class(component)
        if not found or (found[0].path, found[1].start) in seen:
            continue
        source, block = found
        seen.add((source.path, block.start))
        body, base = source.body(block), block.start + 1
        for read in _READ_EXTRA_INTENT.finditer(body):
            sink = re.search(r'\b(?:startActivity|startActivityForResult|startService|startForegroundService|'
                             r'sendBroadcast)\s*\(\s*%s\s*[,)]' % read.group(1), body)
            if sink and not re.search(r'\b%s\??\.(?:component|`?package`?|resolveActivity)|callingPackage|'
                                      r'callingActivity|removeFlags|\.setPackage\(' % read.group(1), body):
                yield _hit(source, base + sink.start(), 'android.exported-intent-redirection', 'low', 'security',
                           N_('{component} is exported and starts an Intent that the calling app supplied: that app can '
                           'reach screens and data it has no access to. Check the target before starting it'),
                           component=block.name)
        for read in _READ_TEXT.finditer(body):
            name = read.group(1)
            sink = re.search(r'\bloadUrl\s*\(\s*%s\s*[,)!]' % name, body)
            checked = re.search(r'\b%s\??\.(?:startsWith|matches|equals|toUri\(\)\.host|host)|'
                                r'(?:parse|is\w+)\s*\(\s*%s\b|\b%s\s*(?:==|!=|in\b)' % (name, name, name), body)
            if sink and not checked:
                yield _hit(source, base + sink.start(), 'android.exported-url-to-webview', 'low', 'security',
                           N_('{component} is exported and loads a URL that the calling app supplied: that app can show '
                           'its own page inside this app. Allow only your own hosts'), component=block.name)
        direct = _DIRECT_LOAD.search(body)
        if direct:
            yield _hit(source, base + direct.start(), 'android.exported-url-to-webview', 'low', 'security',
                       N_('{component} is exported and loads a URL that the calling app supplied: that app can show '
                       'its own page inside this app. Allow only your own hosts'), component=block.name)


FILE_RULES = (unscoped_coroutine, webview_settings, blocking_on_main_thread, context_leak)


def run_rules(project: Project, paths: List[str]) -> List[Hit]:
    """File rules on the given files, component rules on the whole project"""
    hits: List[Hit] = []
    for path in paths:
        source = project.sources.get(path)
        if source:
            for rule in FILE_RULES:
                hits.extend(rule(project, source))
    hits.extend(h for h in exported_input(project) if h.file in set(paths))
    return hits
