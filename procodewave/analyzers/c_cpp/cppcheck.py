"""cppcheck's in-function checks: only the ids that were right on the sample and real projects are kept"""
from __future__ import annotations

from typing import List, Optional

from procodewave.core.finding import Finding
from procodewave.i18n import N_, t

from ..base import AnalyzerContext, as_path_argument, chunks, find_executable, run_process
from .source import Source

# cppcheck id > (rule id, severity, category, message). Type checks of format strings are left out: cppcheck guesses
# `#if` configurations and reports mismatches that no build has. arrayIndexOutOfBounds is left out too: its path through
# a call missed that a copy loop stops at the terminator (libuv src/strscpy.c)
# 'low' until a rule has a hand-checked finding on a real public project (memory-leak has one)
_LEAK = ('c.memory-leak', 'medium', 'defect', N_('This memory is never freed on this path: {detail}'))
_CHECKS = {
    'memleak': _LEAK,
    'memleakOnRealloc': _LEAK,
    'resourceLeak': ('c.resource-leak', 'low', 'defect', N_('This handle is never closed on this path: {detail}')),
    'deallocuse': ('c.use-after-free', 'low', 'defect', N_('Memory is used after it was freed: {detail}')),
    'doubleFree': ('c.double-free', 'low', 'defect', N_('Memory is freed twice: {detail}')),
    'mismatchAllocDealloc': ('c.mismatched-free', 'low', 'defect',
                             N_('Memory is released with the wrong function: {detail}')),
    'bufferAccessOutOfBounds': ('c.buffer-overflow', 'low', 'security', N_('A buffer is written past its end: {detail}')),
    'wrongPrintfScanfArgNum': ('c.format-argument-count', 'low', 'defect',
                               N_('The format string and its arguments do not match: {detail}')),
}
_SOURCE_SUFFIXES = ('.c', '.cc', '.cpp', '.cxx')


def run_cppcheck(ctx: AnalyzerContext, added: dict) -> Optional[List[Finding]]:
    """Findings on added lines of the changed files; None when cppcheck is not installed"""
    executable = find_executable('cppcheck', ctx.repo_root, ctx.is_trusted)
    if not executable:
        return None
    files = [f for f in ctx.changed_files if f.endswith(_SOURCE_SUFFIXES) and (ctx.repo_root / f).is_file()]
    findings: List[Finding] = []
    source = Source(ctx.repo_root)
    for group in chunks(files):
        done = run_process([executable, '--enable=warning', '--quiet', '--max-configs=4',
                            '--template={file}|{line}|{id}|{message}', *map(as_path_argument, group)], ctx.repo_root)
        for record in done.stderr.split('\n'):
            parts = record.split('|', 3)
            if len(parts) != 4 or parts[2] not in _CHECKS or not parts[1].isdigit():
                continue
            file, line = parts[0].replace('\\', '/'), int(parts[1])
            file = file[2:] if file.startswith('./') else file
            if line not in added.get(file, set()):
                continue
            rule_id, severity, category, message = _CHECKS[parts[2]]
            findings.append(Finding(rule_id=rule_id, severity=severity, category=category, file=file, line=line,
                                    message=t(message, detail=parts[3].strip()), evidence=source.raw(file)[line - 1].strip(),
                                    analyzer='c-cpp'))
    return findings
