"""One rule result, before it becomes a Finding"""
from __future__ import annotations

from dataclasses import dataclass

from .source import Source


@dataclass
class Hit:
    rule_id: str
    severity: str
    category: str
    file: str
    line: int
    message: str
    values: dict


def make_hit(source: Source, offset: int, rule_id: str, severity: str, category: str, message: str, **values) -> Hit:
    return Hit(rule_id, severity, category, source.path, source.line_of(offset), message, values)
