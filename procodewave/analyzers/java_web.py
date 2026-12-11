"""java-web analyzer: wraps static_analyzer.analyze_changes and converts its warnings to Findings."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from procodewave.core.diffutil import locate_added, parse_diff
from procodewave.core.finding import Finding

from .base import Analyzer, AnalyzerContext

_JAVA_WEB_EXTS = ('.java', '.jsp', '.jspf', '.tag', '.xml', '.js')
_LOC_RE = re.compile(r'''^(?P<file>[^\s"'()|]+?):(?P<line>\d+)(?:\s*\|\s*(?P<code>.*))?$''')

# type -> (severity, category)
_TYPES: Dict[str, Tuple[str, str]] = {
    'SQL_INJECTION_HINT': ('high', 'security'),
    'AUTH_BYPASS_HINT': ('high', 'security'),
    'XSS_HTML_HINT': ('medium', 'security'),
    'SESSION_NPE_UNBOXING': ('medium', 'defect'),
    'EXCEPTION_MSG_NULL_DEREF': ('medium', 'defect'),
    'UNCAUGHT_JAVA_ERROR_FALLBACK': ('medium', 'defect'),
    'CLASSLOADER_DRIVER_LEAK': ('medium', 'defect'),
    'ES_HIT_FIELDS_STRING_CAST': ('medium', 'defect'),
    'GFS_PATH_EMPTY_RISK': ('medium', 'defect'),
    'EXTERNAL_PROC_ARG_NULL_RISK': ('medium', 'defect'),
    'NULL_ONLY_CHECK_ON_STRING_FIELD': ('low', 'defect'),
}


def _rule(t: str) -> str:
    return 'java-web.' + t.lower().replace('_', '-')


def convert_report(report: Dict[str, Any], diff_files: Sequence[Any], analyzer: str = 'java-web') -> List[Finding]:
    out: List[Finding] = []

    def locate(snippet: str, path: str = '') -> Tuple[str, int]:
        return locate_added(diff_files, snippet, path)

    for w in report.get('runtime_warnings') or []:
        snippet = str(w.get('code_snippet', ''))
        m = _LOC_RE.match(snippet)
        if m:
            f, ln, code = m.group('file'), int(m.group('line')), m.group('code') or ''
        else:
            f, ln = locate(snippet)
            code = snippet
        sev, cat = _TYPES.get(w.get('type', ''), ('medium', 'defect'))
        out.append(Finding(_rule(w.get('type', 'runtime')), sev, cat, f, ln, w.get('message', ''),
                           evidence=code[:200], analyzer=analyzer))

    for s in report.get('security_warnings') or []:
        f, _, ln = str(s.get('location', '')).rpartition(':')
        sev, cat = _TYPES.get(s.get('type', ''), ('medium', 'security'))
        out.append(Finding(_rule(s.get('type', 'security')), sev, cat, f, int(ln) if ln.isdigit() else 0,
                           s.get('message', ''), evidence=str(s.get('snippet', ''))[:200], analyzer=analyzer))

    for c in report.get('call_inconsistencies') or []:
        out.append(Finding(
            'java-web.call-inconsistency', 'medium', 'sideeffect', c.get('file', ''), int(c.get('line') or 0),
            f"`{c.get('core_call')}` 호출 뒤 `{c.get('missing_call')}` 누락 의심 ({c.get('branch', '')})",
            evidence=str(c.get('snippet', ''))[:200], analyzer=analyzer))

    for u in report.get('unread_dto_getters') or []:
        f, ln = locate(str(u.get('getter_name', '')) or str(u.get('field_name', '')), u.get('dto_file', ''))
        out.append(Finding('java-web.unread-dto-getter', 'low', 'sideeffect', u.get('dto_file', ''), ln,
                           u.get('message', ''), evidence=str(u.get('getter_name', '')), analyzer=analyzer))

    for h in report.get('handler_key_inconsistencies') or []:
        out.append(Finding('java-web.handler-key-missing', 'medium', 'sideeffect', h.get('missing_file', ''),
                           int(h.get('missing_line') or 0), h.get('message', ''),
                           evidence=str(h.get('handler_func', '')), analyzer=analyzer))
    return out


class JavaWebAnalyzer(Analyzer):
    name = 'java-web'

    def applies(self, profile: Any, changed_files: Sequence[str]) -> bool:
        return any(f.lower().endswith(_JAVA_WEB_EXTS) for f in changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        from procodewave import static_analyzer as sa
        from procodewave.git_ops import get_repo_cache_dir

        cache_dir = Path(ctx.cache_dir) if ctx.cache_dir else get_repo_cache_dir(ctx.repo_root)
        report = sa.analyze_changes(ctx.repo_root, cache_dir, ctx.diff_text,
                                    ctx.target_label or 'review', ctx.commit_hash)
        ctx.extras[self.name] = sa.format_markdown_report(report)
        return convert_report(report, parse_diff(ctx.diff_text), self.name)
