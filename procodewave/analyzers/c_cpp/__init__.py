"""C and C++: cppcheck inside one function; ownership followed across functions and files when `cross_file` is on"""
from __future__ import annotations

from typing import List, Sequence

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.engines.joern import build_call_graph
from procodewave.git_command import run_git
from procodewave.i18n import N_, t
from procodewave.joern_indexer import resolve_joern_bin

from ..base import Analyzer, AnalyzerContext
from .cppcheck import run_cppcheck
from .ownership import Program, leaked_allocations, use_after_free
from .source import Source

_SUFFIXES = ('.c', '.h', '.cpp', '.cc', '.cxx', '.hpp')
# 'low' until a rule has a hand-checked finding on a real public project
_RULES = {
    'c.use-after-free-through-call': ('low', N_('`{name}` is used after `{function}` ({place}) has freed it')),
    'c.leak-of-returned-allocation': ('low', N_('`{name}` is new memory from `{function}` ({place}) and is never '
                                                   'freed, returned or stored')),
}


def _is_checked_out(ctx: AnalyzerContext) -> bool:
    """The engine reads the working tree, so it only fits a review of what is checked out"""
    if not ctx.commit_hash:
        return True
    head = run_git(ctx.repo_root, ['rev-parse', 'HEAD', ctx.commit_hash + '^{commit}']).stdout.split()
    return len(head) == 2 and head[0] == head[1]


def _cross_file_findings(ctx: AnalyzerContext, added: dict) -> List[Finding]:
    """Ownership rules whose path has a changed line"""
    if not resolve_joern_bin() or not _is_checked_out(ctx):
        ctx.notes.append(t('Calls across C and C++ files were not traced: Joern is not installed or the reviewed '
                           'commit is not checked out'))
        return []
    graph = build_call_graph(ctx.repo_root, 'c')
    if graph.not_checked:
        ctx.extras['c-cpp'] = '; '.join(graph.not_checked)
    program = Program(graph, Source(ctx.repo_root))
    findings = []
    for hit in use_after_free(program) + leaked_allocations(program):
        changed = next((p for p in hit.places if p[1] in added.get(p[0], set())), None)
        if not changed:
            continue
        severity, message = _RULES[hit.rule_id]
        findings.append(Finding(rule_id=hit.rule_id, severity=severity, category='defect', file=changed[0],
                                line=changed[1], message=t(message, **hit.values),
                                evidence=program.source.raw(changed[0])[changed[1] - 1].strip(), analyzer='c-cpp'))
    return findings


class CCppAnalyzer(Analyzer):
    name = 'c-cpp'

    def applies(self, profile, changed_files: Sequence[str]) -> bool:
        return any(f.endswith(_SUFFIXES) for f in changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        added = {f.path: {number for number, _ in f.added} for f in parse_diff(ctx.diff_text)}
        in_function = run_cppcheck(ctx, added)
        if in_function is None:
            ctx.notes.append(t('cppcheck is not installed: leaks and overflows inside one function were not checked'))
        # off unless asked: no true hit on a public project yet, and it parses the whole repository every time
        across_files = _cross_file_findings(ctx, added) if ctx.options.get('cross_file') is True else []
        return (in_function or []) + across_files
