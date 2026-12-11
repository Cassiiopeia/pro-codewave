"""java-web 분석기: analyze_changes 결과 > Finding"""
from __future__ import annotations

import contextlib
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from procodewave.core.diffutil import locate_added, parse_diff
from procodewave.core.finding import Finding
from procodewave.endpoint_indexer import build_endpoint_mapping
from procodewave.sql_indexer import build_sql_mapping

from ..base import Analyzer, AnalyzerContext
from .analyze import analyze_changes
from .report import format_markdown_report

_JAVA_WEB_EXTS = ('.java', '.jsp', '.jspf', '.tag', '.xml', '.js')
# order by 뒤의 치환은 대개 코드에서 만든 정렬 컬럼 (바인딩 불가 문법)
_ORDER_BY_ONLY = re.compile(r'^(?:(?!\$\{|\$\w+\$).)*\border\s+by\s+(?:[\w.]+(?:\s+(?:asc|desc))?\s*,\s*)*\$', re.I)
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
        if s.get('type') == 'SQL_INJECTION_HINT' and _ORDER_BY_ONLY.match(str(s.get('snippet', ''))):
            sev = 'low'
        out.append(Finding(_rule(s.get('type', 'security')), sev, cat, f, int(ln) if ln.isdigit() else 0,
                           s.get('message', ''), evidence=str(s.get('snippet', ''))[:200], analyzer=analyzer))

    for c in report.get('call_inconsistencies') or []:
        out.append(Finding(
            'java-web.call-inconsistency', 'low', 'sideeffect', c.get('file', ''), int(c.get('line') or 0),
            f"`{c.get('core_call')}` 호출 뒤 `{c.get('missing_call')}` 누락 의심",
            evidence=str(c.get('snippet', ''))[:200], analyzer=analyzer))

    for u in report.get('unread_dto_getters') or []:
        f, ln = locate(str(u.get('getter_name', '')) or str(u.get('field_name', '')), u.get('dto_file', ''))
        out.append(Finding('java-web.unread-dto-getter', 'low', 'sideeffect', u.get('dto_file', ''), ln,
                           u.get('message', ''), evidence=str(u.get('getter_name', '')), analyzer=analyzer))
    return out


def _refresh_index(repo_root: Path, cache_dir: Path) -> None:
    """SQL·엔드포인트 색인 갱신 (init 생략 시에도 영향 분석 유지, 바뀐 파일만 재파싱)"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    # stdout 은 리뷰 결과 전용
    with contextlib.redirect_stdout(sys.stderr):
        build_sql_mapping(repo_root, cache_dir / 'sql_mapping.json')
        build_endpoint_mapping(repo_root, cache_dir / 'endpoint_mapping.json')


class JavaWebAnalyzer(Analyzer):
    name = 'java-web'

    def applies(self, profile: Any, changed_files: Sequence[str]) -> bool:
        return any(f.lower().endswith(_JAVA_WEB_EXTS) for f in changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        from procodewave.git_ops import get_repo_cache_dir

        cache_dir = Path(ctx.cache_dir) if ctx.cache_dir else get_repo_cache_dir(ctx.repo_root)
        _refresh_index(ctx.repo_root, cache_dir)
        report = analyze_changes(ctx.repo_root, cache_dir, ctx.diff_text,
                                    ctx.target_label or 'review', ctx.commit_hash)
        # 형제 호출 누락은 오탐이 많아 설정으로 켠 경우만
        if not ctx.options.get('call_inconsistency'):
            report['call_inconsistencies'] = []
        ctx.extras[self.name] = format_markdown_report(report)
        return convert_report(report, parse_diff(ctx.diff_text), self.name)
