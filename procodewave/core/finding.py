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
        """줄 이동에 안 흔들리는 식별자 (규칙, 파일, 근거 코드)"""
        basis = '|'.join((self.rule_id, self.file, ' '.join((self.evidence or self.message).split())))
        return hashlib.sha1(basis.encode('utf-8', 'replace')).hexdigest()[:20]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# 테스트 코드에서는 의도된 값이 대부분인 규칙 (실제 토큰 형식·개인키는 제외)
_LOWERED_IN_TESTS = {'generic.hardcoded-secret', 'generic.dynamic-eval', 'generic.os-command',
                     'generic.tls-verify-disabled'}
# 폴더: tests, spec, integration_test, FooTests(Swift·Xcode) 등
_TEST_PATH = re.compile(r'(?:^|/)(?:[Tt]ests?|testdata|__tests__|src/test|spec|integration_test|androidTest|\w+Tests)/|(?:_test\.go|_test\.py|\.(?:test|spec)\.[jt]sx?|Tests?\.java)$|(?:^|/)test_[^/]+\.py$')


def lower_test_findings(findings: List['Finding']) -> List['Finding']:
    """테스트 코드의 지적은 '낮음' (표시는 하되 병합을 막지 않음)"""
    for finding in findings:
        if finding.rule_id in _LOWERED_IN_TESTS and _TEST_PATH.search(finding.file):
            finding.severity = 'low'
    return findings
