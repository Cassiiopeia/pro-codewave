"""Semgrep adapter: runs `semgrep --json` on changed files when installed."""
from __future__ import annotations

import json
from typing import List

from procodewave.core.finding import Finding
from procodewave.i18n import t

from .base import (Analyzer, AnalyzerContext, AnalyzerSkipped, as_path_argument, chunks, find_executable,
                   normalize_path, run_process)

_SEV = {'ERROR': 'high', 'WARNING': 'medium', 'INFO': 'low'}


class SemgrepAnalyzer(Analyzer):
    name = 'semgrep'

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        exe = find_executable('semgrep', ctx.repo_root, ctx.is_trusted)
        if not exe:
            raise AnalyzerSkipped(t('semgrep: executable not found; skipped (pip install semgrep)'))
        config = str(ctx.options.get('config') or 'auto')
        timeout = int(ctx.options.get('timeout') or 600)
        out: List[Finding] = []
        for batch in chunks(ctx.changed_files):
            proc = run_process([exe, '--config', config, '--json', '--quiet', *map(as_path_argument, batch)], ctx.repo_root, timeout)
            try:
                data = json.loads(proc.stdout or '')
            except ValueError:
                raise RuntimeError(t('semgrep failed (rc={code}): {detail}', code=proc.returncode,
                                     detail=(proc.stderr or proc.stdout or '')[-300:].strip()))
            for r in data.get('results') or []:
                extra = r.get('extra') or {}
                meta = extra.get('metadata') or {}
                secure = 'security' in str(meta.get('category', '')).lower() or bool(meta.get('cwe'))
                out.append(Finding(
                    rule_id=str(r.get('check_id') or 'semgrep'),
                    severity=_SEV.get(str(extra.get('severity', '')).upper(), 'medium'),
                    category='security' if secure else 'defect',
                    file=normalize_path(ctx.repo_root, str(r.get('path') or '')),
                    line=int((r.get('start') or {}).get('line') or 0),
                    end_line=int((r.get('end') or {}).get('line') or 0),
                    message=str(extra.get('message') or '').strip(),
                    evidence=str(extra.get('lines') or '').strip()[:300], analyzer=self.name))
        return out
