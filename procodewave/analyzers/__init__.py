"""Analyzer registry: built-ins + `procodewave.analyzers` entry points."""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

ENTRY_POINT_GROUP = 'procodewave.analyzers'


def _builtin() -> Dict[str, Callable[[], Any]]:
    from .c_cpp import CCppAnalyzer
    from .command import CommandAnalyzer
    from .csharp import CSharpAnalyzer
    from .generic import GenericAnalyzer
    from .java_web import JavaWebAnalyzer
    from .javascript import JavaScriptAnalyzer
    from .kotlin_android import KotlinAndroidAnalyzer
    from .presets import PRESETS
    from .semgrep import SemgrepAnalyzer
    from .versions import VersionRulesAnalyzer

    reg: Dict[str, Callable[[], Any]] = {
        'java-web': JavaWebAnalyzer,
        'c-cpp': CCppAnalyzer,
        'csharp': CSharpAnalyzer,
        'kotlin-android': KotlinAndroidAnalyzer,
        'javascript': JavaScriptAnalyzer,
        'generic': GenericAnalyzer,
        'semgrep': SemgrepAnalyzer,
        'command': CommandAnalyzer,
        'version-rules': VersionRulesAnalyzer,
    }
    for pname, preset in PRESETS.items():
        reg[pname] = (lambda n=pname, p=preset: CommandAnalyzer(n, p))
    return reg


def _entry_points():
    from importlib import metadata
    try:
        eps = metadata.entry_points()
        if hasattr(eps, 'select'):
            return list(eps.select(group=ENTRY_POINT_GROUP))
        return list(eps.get(ENTRY_POINT_GROUP, []))
    except Exception:  # noqa: BLE001 - broken metadata must not break a review
        return []


def available_analyzers() -> Dict[str, Callable[[], Any]]:
    reg = _builtin()
    for ep in _entry_points():
        if ep.name in reg:
            continue
        reg[ep.name] = (lambda e=ep: _instantiate(e.load()))
    return reg


def _instantiate(obj: Any) -> Any:
    return obj() if isinstance(obj, type) else obj


def get_analyzer(name: str) -> Optional[Any]:
    factory = available_analyzers().get(name)
    return factory() if factory else None
