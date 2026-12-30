"""Android rules that need more than one line of context. A rule stays silent when it is not sure

Severity is 'low' for a rule that has no hand-checked finding on a real public project yet
"""
from __future__ import annotations

import re
from typing import Iterator, List, Optional

from procodewave.i18n import N_

from .coroutine_rule import unscoped_coroutine
from .entry_points import CALLBACKS
from .hit import Hit, make_hit
from .project import Project
from .source import Source, runs_in_place


_FILE_URL_ACCESS = re.compile(r'\b(?:setAllow(Universal|File)AccessFromFileURLs\s*\(\s*true|'
                              r'allow(Universal|File)AccessFromFileURLs\s*=\s*true)\b')
_RUN_BLOCKING = re.compile(r'\brunBlocking\b\s*[({<]')
_CLICK = re.compile(r'\b(?:setOnClickListener|setOnLongClickListener|onClick)\b')
_HOLDER = re.compile(r'\b(?:lateinit\s+)?var\s+(\w+)\s*:\s*((?:\w*Activity|Context|Fragment|View|\w+View))\??')
_UI_THIS = r'(?:this(?:@\w+)?|requireActivity\(\)|requireContext\(\)|activity!{0,2})'


_ANY_ORIGIN_MESSAGE = N_('A page loaded from a file can read any origin. Keep this off and serve local content '
                         'through WebViewAssetLoader')
_LOCAL_FILES_MESSAGE = N_('A page loaded from a file can read other local files. Keep this off and serve local content '
                          'through WebViewAssetLoader')


def webview_settings(project: Project, source: Source) -> Iterator[Hit]:
    for match in _FILE_URL_ACCESS.finditer(source.code):
        is_universal = (match.group(1) or match.group(2)) == 'Universal'
        yield make_hit(source, match.start(), 'android.webview-file-url-access', 'high' if is_universal else 'medium',
                   'security', _ANY_ORIGIN_MESSAGE if is_universal else _LOCAL_FILES_MESSAGE)
    for block in source.blocks:
        if block.kind != 'fun' or block.name != 'onReceivedSslError':
            continue
        body = source.body(block)
        proceed = re.search(r'\bproceed\s*\(\s*\)', body)
        if proceed and not re.search(r'\b(?:if|when|cancel)\b', body):
            yield make_hit(source, block.start + 1 + proceed.start(), 'android.webview-ignores-ssl-errors', 'low',
                       'security', N_('Every certificate error is accepted, so anyone on the network can read and change '
                       'this page. Cancel the request instead'))


def _is_on_main_thread(project: Project, source: Source, offset: int) -> Optional[str]:
    """Name of the UI callback that runs this code directly; None when unsure"""
    for block in reversed(source.around(offset)):
        if block.kind == 'lambda':
            if _CLICK.search(block.header.strip().split('\n')[-1]):
                return 'onClick'
            if not runs_in_place(block.header):
                return None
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
            yield make_hit(source, match.start(), 'android.run-blocking-on-main-thread', 'medium', 'defect',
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
            yield make_hit(source, offset, 'android.context-leak', 'low', 'defect',
                       N_('{holder}.{name} keeps a {type} for as long as the process lives, and {caller} hands it a '
                       'screen: that screen is never freed. Store applicationContext or clear it'),
                       holder=owner, name=name, type=match.group(2), caller=caller)


_READ_EXTRA_INTENT = re.compile(r'\b(?:val|var)\s+(\w+)\s*(?::\s*Intent\??\s*)?=\s*[^\n]*\bintent\b[^\n]*'
                                r'(?:getParcelableExtra(?:Compat)?\s*(?:<\s*Intent\s*>|\([^\n]*Intent::class))')
_READ_TEXT = re.compile(r'\b(?:val|var)\s+(\w+)\s*(?::\s*String\??\s*)?=\s*[^\n]*\bintent\??\.'
                        r'(?:getStringExtra\s*\(|data\??\.toString\(\)|dataString\b)')
_CONDITION = re.compile(r'\b(?:if|when|while|require|check)\s*\(')
_BRANCH_OR_PREDICATE = re.compile(r'[^\n{;]*->|\b(?:takeIf|takeUnless|filter)\s*\{[^}]*\}')
_DIRECT_LOAD = re.compile(r'\bloadUrl\s*\(\s*intent\??\.(?:getStringExtra\s*\(|data\??\.toString\(\)|dataString\b)')


def _is_in_a_condition(body: str, name: str) -> bool:
    """The value takes part in some condition: it may be validated there"""
    used = re.compile(r'\b%s\b' % name)
    for match in _CONDITION.finditer(body):
        depth, end = 1, match.end()
        while depth and end < len(body):
            depth += {'(': 1, ')': -1}.get(body[end], 0)
            end += 1
        if used.search(body[match.end():end]):
            return True
    # `when { ... -> }` branches and predicate lambdas
    return any(used.search(found.group(0)) for found in _BRANCH_OR_PREDICATE.finditer(body))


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
                yield make_hit(source, base + sink.start(), 'android.exported-intent-redirection', 'low', 'security',
                           N_('{component} is exported and starts an Intent that the calling app supplied: that app can '
                           'reach screens and data it has no access to. Check the target before starting it'),
                           component=block.name)
        for read in _READ_TEXT.finditer(body):
            name = read.group(1)
            sink = re.search(r'\bloadUrl\s*\(\s*%s\s*[,)!]' % name, body)
            checked = _is_in_a_condition(body, name) or re.search(r'\b%s\??\.(?:startsWith|matches|equals|toUri\(\)\.host|host)|'
                                r'(?:parse|is\w+)\s*\(\s*%s\b|\b%s\s*(?:==|!=|in\b)' % (name, name, name), body)
            if sink and not checked:
                yield make_hit(source, base + sink.start(), 'android.exported-url-to-webview', 'low', 'security',
                           N_('{component} is exported and loads a URL that the calling app supplied: that app can show '
                           'its own page inside this app. Allow only your own hosts'), component=block.name)
        direct = _DIRECT_LOAD.search(body)
        if direct:
            yield make_hit(source, base + direct.start(), 'android.exported-url-to-webview', 'low', 'security',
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
