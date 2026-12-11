"""Finding: the only thing the core knows about analyzer output."""
from __future__ import annotations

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

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
