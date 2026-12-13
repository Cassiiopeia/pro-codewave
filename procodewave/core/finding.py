"""Finding: the only thing the core knows about analyzer output."""
from __future__ import annotations

import re

import hashlib
from dataclasses import asdict, dataclass
from typing import Any, Dict

SEVERITY_ORDER = ['info', 'low', 'medium', 'high', 'critical']
CATEGORIES = ('defect', 'security', 'sideeffect', 'style')


def severity_rank(severity: str) -> int:
    try:
        return SEVERITY_ORDER.index((severity or '').lower())
    except ValueError:
        return 0


@dataclass
class Finding:
    rule_id: str
    severity: str  # critical|high|medium|low|info
    category: str  # defect|security|sideeffect|style
    file: str
    line: int
    message: str
    end_line: int = 0
    evidence: str = ''
    analyzer: str = ''

    @property
    def fingerprint(self) -> str:
        """Identifier that survives moved lines (rule, file, evidence code)"""
        basis = '|'.join((self.rule_id, self.file, ' '.join((self.evidence or self.message).split())))
        return hashlib.sha1(basis.encode('utf-8', 'replace')).hexdigest()[:20]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# rules whose hits in test code are mostly intended (real token formats and private keys excluded)
_LOWERED_IN_TESTS = {'generic.hardcoded-secret', 'generic.dynamic-eval', 'generic.os-command',
                     'generic.tls-verify-disabled'}
_TEST_PATH = re.compile(r'(?:^|/)(?:tests?|testdata|__tests__|src/test)/|(?:_test\.go|_test\.py|\.(?:test|spec)\.[jt]sx?|Tests?\.java)$|(?:^|/)test_[^/]+\.py$')


def lower_test_findings(findings: List['Finding']) -> List['Finding']:
    """Findings in test code are 'low' (shown, but they do not block a merge)"""
    for finding in findings:
        if finding.rule_id in _LOWERED_IN_TESTS and _TEST_PATH.search(finding.file):
            finding.severity = 'low'
    return findings
