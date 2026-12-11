"""Language-agnostic scan of ADDED diff lines: secrets, dangerous APIs, disabled TLS verification."""
from __future__ import annotations

import re
from typing import Callable, List, Optional, Pattern, Tuple

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding

from .base import Analyzer, AnalyzerContext

_PLACEHOLDER = re.compile(
    r'^(?:\$\{.*\}|\$\(.*\)|\$[A-Za-z_]\w*|\$env:\w+|<.*>|\{\{.*\}\}|%.*%|x{3,}|\*{3,}|\.{3,}|changeme|change[_-]?me|your[_-].*|'
    r'example.*|dummy.*|placeholder.*|test|null|none|env\..*|process\.env.*|os\.environ.*)$', re.I)

# (rule_id, severity, category, regex, message, redact_group)
_RULES: List[Tuple[str, str, str, Pattern[str], str, int]] = [
    ('generic.private-key', 'critical', 'security',
     re.compile(r'-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----'),
     '개인키가 소스에 포함됨', 0),
    ('generic.aws-access-key', 'critical', 'security',
     re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'), 'AWS 액세스 키 노출', 0),
    ('generic.github-token', 'critical', 'security',
     re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b'), 'GitHub 토큰 노출', 0),
    ('generic.slack-token', 'high', 'security',
     re.compile(r'\bxox[baprs]-[A-Za-z0-9-]{10,}'), 'Slack 토큰 노출', 0),
    ('generic.hardcoded-secret', 'high', 'security',
     re.compile(r'''(?i)[A-Za-z0-9_.-]*(?:passw(?:or)?d|pwd|secret|api[_-]?key|auth[_-]?token|access[_-]?token|access[_-]?key)'''
                r'''[A-Za-z0-9_.-]*["']?\s*[:=]\s*["']([^"'\s]{8,})["']'''),
     '비밀번호/키/토큰으로 보이는 값이 하드코딩됨 (환경변수·시크릿 저장소 사용 검토)', 1),
    ('generic.dynamic-eval', 'high', 'security',
     re.compile(r'(?<![.\w])(?:eval|exec)\s*\(\s*(?!["\'`])[A-Za-z_(]|new\s+Function\s*\(\s*(?!["\'`])[A-Za-z_]'),
     '변수를 eval/exec 로 실행 (코드 주입 위험)', 0),
    ('generic.os-command', 'high', 'security',
     re.compile(r'\bos\.(?:system|popen)\s*\((?!\s*["\'][^"\'{}%]*["\']\s*\))|subprocess\.\w+\([^)]*shell\s*=\s*True'
                r'|Runtime\.getRuntime\(\)\.exec\(\s*(?!")'),
     '셸/OS 명령을 변수 또는 shell=True 로 실행 (명령 주입 위험)', 0),
    ('generic.tls-verify-disabled', 'high', 'security',
     re.compile(r'verify\s*=\s*False|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true'
                r'|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*["\']?0|CURLOPT_SSL_VERIFY(?:PEER|HOST)\s*,\s*(?:false|0)'
                r'|_create_unverified_context|ALLOW_ALL_HOSTNAME_VERIFIER|TrustAllCerts|\bcurl\b[^|]*\s(?:-k|--insecure)\b'),  # pro-codewave:ignore
     'TLS 인증서 검증 비활성화', 0),
    ('generic.todo-security', 'low', 'security',  # pro-codewave:ignore
     re.compile(r'(?i)\b(?:TODO|FIXME|XXX|HACK)\b.*\b(?:security|insecure|vuln\w*|auth\w*|password|secret|sanitiz\w+|xss|csrf|injection)\b'),  # pro-codewave:ignore
     '보안 관련 TODO/FIXME 가 남아 있음', 0),
]

_SKIP_SUFFIX = ('.min.js', '.min.css', '.map', '.lock', 'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml',
                '.png', '.jpg', '.jpeg', '.gif', '.ico', '.pdf', '.zip', '.jar', '.class', '.woff', '.woff2')
_MAX_LINE = 2000
# 이 표시가 있는 줄은 검사 제외 (의도된 예시, 규칙 정의, 테스트 데이터)
IGNORE_MARKER = 'pro-codewave:ignore'
_MASKED = {'generic.aws-access-key', 'generic.github-token', 'generic.slack-token', 'generic.hardcoded-secret'}


def _mask(text: str, m: 're.Match[str]', group: int) -> str:
    s, e = m.span(group)
    secret = text[s:e]
    shown = secret[:4] + '***' if len(secret) > 8 else '***'
    return (text[:s] + shown + text[e:]).strip()[:200]


class GenericAnalyzer(Analyzer):
    name = 'generic'

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        out: List[Finding] = []
        for df in parse_diff(ctx.diff_text):
            if df.deleted or df.path.lower().endswith(_SKIP_SUFFIX):
                continue
            for no, text in df.added:
                if len(text) > _MAX_LINE or IGNORE_MARKER in text:
                    continue
                for rule_id, sev, cat, rx, msg, grp in _RULES:
                    m = rx.search(text)
                    if not m:
                        continue
                    if rule_id == 'generic.hardcoded-secret' and _PLACEHOLDER.match(m.group(1)):
                        continue
                    secret_rule = rule_id in _MASKED
                    out.append(Finding(
                        rule_id=rule_id, severity=sev, category=cat, file=df.path, line=no, message=msg,
                        evidence=_mask(text, m, grp) if secret_rule else text.strip()[:200],
                        analyzer=self.name))
        return out
