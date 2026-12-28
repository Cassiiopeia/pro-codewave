"""Language-agnostic scan of ADDED diff lines: secrets, dangerous APIs, disabled TLS verification."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Pattern, Tuple

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.i18n import t

from .base import Analyzer, AnalyzerContext

_PLACEHOLDER = re.compile(
    r'^(?:\$\{.*\}|\$\(.*\)|\$[A-Za-z_]\w*|\$env:\w+|<.*>|\{\{.*\}\}|%.*%|x{3,}|\*{3,}|\.{3,}|changeme|change[_-]?me|your[_-].*|'
    r'example.*|dummy.*|placeholder.*|test|null|none|env\..*|process\.env.*|os\.environ.*)$', re.I)

_RULE_PACK_PATH = Path(__file__).with_name('generic_rules.json')
_RULES: List[Tuple[str, str, str, Pattern[str], str, int, Tuple[str, ...]]] = [
    (
        r['rule_id'],
        r['severity'],
        r['category'],
        re.compile(r['pattern']),
        r['message'],
        r['redact_group'],
        tuple(s.lower() for s in r.get('suffixes', ())),
    )
    for r in json.loads(_RULE_PACK_PATH.read_text(encoding='utf-8'))['rules']
]

_SKIP_SUFFIX = ('.min.js', '.min.css', '.map', '.lock', 'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml',
                '.png', '.jpg', '.jpeg', '.gif', '.ico', '.pdf', '.zip', '.jar', '.class', '.woff', '.woff2')
_MAX_LINE = 2000
# documents: prose and examples that never run, so only secret-leak rules apply
_DOCUMENT_SUFFIX = ('.md', '.mdx', '.rst', '.adoc')
# lines with this marker are skipped (intentional examples, rule definitions, test data)
IGNORE_MARKER = 'pro-codewave:ignore'
_MASKED = {'generic.aws-access-key', 'generic.github-token', 'generic.slack-token', 'generic.gitlab-token',
           'generic.google-api-key', 'generic.stripe-key', 'generic.npm-token', 'generic.hardcoded-secret'}
# 'password = ...' in documents is an example, so only real token formats and private keys
_DOCUMENT_RULES = (_MASKED - {'generic.hardcoded-secret'}) | {'generic.private-key'}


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
            if df.is_deleted or df.path.lower().endswith(_SKIP_SUFFIX):
                continue
            is_document = df.path.lower().endswith(_DOCUMENT_SUFFIX)
            for no, text in df.added:
                if len(text) > _MAX_LINE or IGNORE_MARKER in text:
                    continue
                for rule_id, sev, cat, rx, msg, grp, suffixes in _RULES:
                    if is_document and rule_id not in _DOCUMENT_RULES:
                        continue
                    if suffixes and not df.path.lower().endswith(suffixes):
                        continue
                    m = rx.search(text)
                    if not m:
                        continue
                    if rule_id == 'generic.hardcoded-secret' and _PLACEHOLDER.match(m.group(1)):
                        continue
                    secret_rule = rule_id in _MASKED
                    out.append(Finding(
                        rule_id=rule_id, severity=sev, category=cat, file=df.path, line=no, message=t(msg),
                        evidence=_mask(text, m, grp) if secret_rule else text.strip()[:200],
                        analyzer=self.name))
        return out
