"""Local output sinks: markdown / sarif / json writers. `path=None` or '-' writes to stdout."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable, Dict, Optional

from procodewave.core.pipeline import ReviewResult
from procodewave.i18n import t


def _write(text: str, path: Optional[str]) -> str:
    if not path or path == '-':
        sys.stdout.write(text if text.endswith('\n') else text + '\n')
        return '-'
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding='utf-8')
    return str(p)


def render_json(result: ReviewResult) -> str:
    return json.dumps({
        'profile': result.profile_name, 'changed_files': result.changed_files, 'notes': result.notes,
        'counts': {s: result.count(s) for s in ('info', 'low', 'medium', 'high', 'critical')},
        'findings': [f.to_dict() for f in result.findings], 'llm_used': bool(result.llm and result.llm.get('llm_used')),
    }, ensure_ascii=False, indent=2)


def write_markdown(result: ReviewResult, path: Optional[str] = None) -> str:
    return _write(result.report_md, path)


def write_sarif(result: ReviewResult, path: Optional[str] = None) -> str:
    return _write(json.dumps(result.to_sarif(), ensure_ascii=False, indent=2), path)


def write_json(result: ReviewResult, path: Optional[str] = None) -> str:
    return _write(render_json(result), path)


SINKS: Dict[str, Callable[[ReviewResult, Optional[str]], str]] = {
    'markdown': write_markdown, 'md': write_markdown, 'sarif': write_sarif, 'json': write_json,
}


def emit(name: str, result: ReviewResult, path: Optional[str] = None) -> str:
    try:
        sink = SINKS[name]
    except KeyError:
        raise ValueError(t('Unknown sink: {name} (available: {known})', name=name, known=', '.join(sorted(SINKS))))
    return sink(result, path)
