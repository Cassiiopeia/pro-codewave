"""C# analyzer: rule findings on added lines, plus callers and entry points of changed functions."""
from __future__ import annotations

import re
from typing import Any, List, Sequence

from procodewave.analyzers.base import Analyzer, AnalyzerContext, AnalyzerSkipped
from procodewave.core.callgraph import CallGraph, EntryPoint
from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.i18n import N_, t

_IGNORE_MARKER = 'pro-codewave:ignore'
# tests, generated and vendored code get no findings
_SKIPPED = re.compile(r'(?:^|/)(?:[\w.]*Tests?|tests?|ThirdParty|third_party|vendor|External|Migrations|Assets/Plugins)/'
                      r'|Tests?\.cs$|\.(?:g|g\.i|designer|generated|Designer)\.cs$')
# on by default: at least 90% right in findings judged by hand on public repositories (#134).
# The others run only when named in the analyzer option `rules`
_DEFAULT_RULES = ('async-void', 'not-disposed')
_CALLER_DEPTH = 3
_MAXIMUM_FUNCTIONS = 15
_MAXIMUM_CALLERS = 5

# rule > (severity, category, message)
_RULES = {
    'async-void': ('medium', 'defect', N_('`{name}` is `async void`: callers cannot await it and an exception in it '
                                          'ends the process. Return `Task`')),
    'blocking-wait': ('medium', 'defect', N_('`{name}` is waited for by blocking inside async code: it can deadlock or '
                                             'starve the thread pool. Use `await`')),
    'not-disposed': ('medium', 'defect', N_('`{name}` is created here and never disposed. Declare it with `using`')),
    'sql-from-string': ('high', 'security', N_('SQL text is built by joining a value from the caller ({name}). '
                                               'Pass it as a query parameter')),
}


def _trace_report(graph: CallGraph, changed: list) -> str:
    lines: List[str] = []
    for function in changed[:_MAXIMUM_FUNCTIONS]:
        callers = graph.callers_of(function.id, _CALLER_DEPTH)
        entries = graph.entry_points_reaching(function.id, _CALLER_DEPTH)
        uncertain = len(graph.uncertain_callers_of(function.id))
        owner = function.owner.split('.')[-1]
        lines.append(f'- `{owner + "." if owner else ""}{function.name}` ({function.file}:{function.line})')
        for step, call in callers[:_MAXIMUM_CALLERS]:
            caller = graph.functions[call.caller]
            lines.append(f'  - {t("called from")} `{caller.name}` {call.file}:{call.line}'
                         + (f' ({t("{count} steps away", count=step)})' if step > 1 else '')
                         + (f' ({t("one of {count} possible targets", count=call.alternatives)})' if call.alternatives > 1 else ''))
        if len(callers) > _MAXIMUM_CALLERS:
            lines.append('  - ' + t('and {count} more', count=len(callers) - _MAXIMUM_CALLERS))
        for entry in entries[:_MAXIMUM_CALLERS]:
            lines.append(f'  - {t("reached from")} {entry.label}')
        if uncertain:
            lines.append('  - ' + t('{count} more calls may reach it, not certain', count=uncertain))
    if len(changed) > _MAXIMUM_FUNCTIONS:
        lines.append('- ' + t('and {count} more', count=len(changed) - _MAXIMUM_FUNCTIONS))
    lines += [f'- {note}' for note in graph.not_checked]
    return '\n'.join(lines)


class CSharpAnalyzer(Analyzer):
    name = 'csharp'

    def applies(self, profile: Any, changed_files: Sequence[str]) -> bool:
        return any(f.lower().endswith('.cs') for f in changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        from procodewave.engines.roslyn import find_sdk, scan

        if not find_sdk(ctx.repo_root):
            raise AnalyzerSkipped(t('C# was not checked: no .NET SDK 8 or later. Install it with `python -m procodewave.engines.dotnet_sdk`'))
        result = scan(ctx.repo_root, ctx.commit_hash)
        if result.failure:  # nothing was checked: say so instead of reporting no finding
            raise AnalyzerSkipped(t('C# was not checked: {reason}', reason=result.failure))
        graph = result.graph
        graph.entry_points = [EntryPoint(**e) for e in result.entry_points]
        added = {f.path: dict(f.added) for f in parse_diff(ctx.diff_text) if not f.is_deleted}
        changed = {}
        for path, lines in added.items():
            changed.update({f.id: f for f in graph.functions_at(path, lines)})
        ctx.extras[self.name] = _trace_report(graph, list(changed.values()))
        wanted = ctx.options.get('rules') or _DEFAULT_RULES
        findings = []
        for found in result.findings:
            if found['rule'] not in wanted:
                continue
            text = added.get(found['file'], {}).get(found['line'])
            if text is None or _IGNORE_MARKER in text or _SKIPPED.search(found['file']):
                continue
            severity, category, message = _RULES[found['rule']]
            # a started and forgotten process leaks only a handle
            if found['name'].startswith('Process '):
                severity = 'low'
            findings.append(Finding(f'csharp.{found["rule"]}', severity, category, found['file'], found['line'],
                                    t(message, name=found['name']), evidence=found['evidence'], analyzer=self.name))
        return findings
