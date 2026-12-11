"""Finding: the only thing the core knows about analyzer output."""
from __future__ import annotations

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
