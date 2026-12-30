"""JavaScript and TypeScript: rules that follow a call to its definition, on top of the shared call graph"""
from __future__ import annotations

from typing import List, Sequence

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.engines.typescript import SUFFIXES
from procodewave.git_command import run_git
from procodewave.i18n import t
from procodewave.repository_files import read_repository_lines

from ..base import Analyzer, AnalyzerContext
from .rules import select
from .trace import trace_with_facts


def _is_checked_out(ctx: AnalyzerContext) -> bool:
    """The engine reads the working tree, so it only fits a review of what is checked out"""
    if not ctx.commit_hash:
        return True
    head = run_git(ctx.repo_root, ['rev-parse', 'HEAD', ctx.commit_hash + '^{commit}']).stdout.split()
    return len(head) == 2 and head[0] == head[1]


class JavaScriptAnalyzer(Analyzer):
    name = 'javascript'

    def applies(self, profile, changed_files: Sequence[str]) -> bool:
        return any(f.endswith(SUFFIXES) for f in changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        if not _is_checked_out(ctx):
            ctx.extras[self.name] = t('Calls across JavaScript files were not traced: the reviewed commit is not checked out')
            return []
        graph, facts = trace_with_facts(ctx.repo_root)
        if graph.not_checked:
            ctx.extras[self.name] = '; '.join(graph.not_checked)
        added = {f.path: {number for number, _ in f.added} for f in parse_diff(ctx.diff_text)}
        findings = []
        for hit in select(facts, added, ctx.options):
            rule, (path, line) = hit['rule'], hit['at']
            lines = read_repository_lines(ctx.repo_root, hit['file'], ctx.commit_hash)
            target = hit['target_file'] if path == hit['file'] else hit['call']
            findings.append(Finding(
                rule_id=rule.rule_id, severity=rule.severity, category=rule.category, file=path, line=line,
                message=t(rule.message, name=hit['name'], target=target, parameter=hit.get('parameter', '')),
                evidence=lines[hit['line'] - 1].strip() if hit['line'] <= len(lines) else '', analyzer=self.name))
        return findings
