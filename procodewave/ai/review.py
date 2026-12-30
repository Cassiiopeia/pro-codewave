"""One change > AI findings. Modes: diff (nothing else), context (+ traced code), deep (may ask for more)"""
from pathlib import Path
from typing import Any, Dict, List, Tuple

from procodewave.core.callgraph import CallGraph
from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.core.pipeline import _default_meta
from procodewave.core.settings import load_effective_settings
from procodewave.diff_reader import get_range_diff_text
from procodewave.engines import tracers
from procodewave.repository import get_procodewave_home
from procodewave.secret_files import withhold_secret_files

from .deep import find_bugs_deeply
from .harness import review_change
from .judge import Session, find_bugs
from .library import Libraries
from .lookup import answer
from .material import collect
from .units import collect as collect_units, lookup_for, traced_graph

MODES = ('diff', 'context', 'deep', 'harness')
_MAXIMUM_DIFF_CHARS = 60_000
_CONTEXT_BUDGET_CHARS = 60_000
_DEEP_BUDGET_CHARS = 200_000
_DEEP_DEPTH = 2


def _language_of(paths: List[str]) -> str:
    """The traced language: the one most changed files are written in"""
    return next(iter(tracers.languages_of(paths)), '')


def _as_finding(item: Dict[str, Any]) -> Finding:
    if 'text' in item:
        return Finding(rule_id='ai.logic-bug', severity=item['severity'], category='defect', file=item['file'],
                       line=int(item['line'] or 0), analyzer='ai', message=item['text'])
    message = f"{item['failing_input']} > {item['actual']} (expected: {item['expected']})"
    is_unverified = 'unchecked' in item
    if is_unverified:
        message = f"Needs checking: {message} | not established: {item['unchecked']}"
    return Finding(rule_id='ai.needs-check' if is_unverified else 'ai.logic-bug',
                   severity='info' if is_unverified else item.get('severity', 'medium'), category='defect',
                   file=item.get('file', ''), line=int(item.get('line') or 0), analyzer='ai', message=message)


def _libraries_of(repo_root: Path, paths: List[str]) -> Libraries:
    """Library source of the pinned versions; declared names are looked up only when the settings allow it"""
    is_allowed = load_effective_settings(repo_root)[0].get('library_lookup_declared') is True
    return Libraries(repo_root, get_procodewave_home() / 'cache' / 'libraries', paths, is_declared_allowed=is_allowed)


def _run_harness(repo_root: Path, base: str, head: str, diff: str,
                 session: Session, report: str) -> Tuple[List[Finding], Dict[str, Any], List[str]]:
    paths = [f.path for f in parse_diff(diff) if not f.is_deleted]
    language = _language_of(paths)
    graph = tracers.build_graph(repo_root, language) if language else CallGraph(engine='none', language='')
    units, not_shown = collect_units(repo_root, base, head, graph, diff)
    libraries = _libraries_of(repo_root, paths)
    lookup = lookup_for(repo_root, base, head, graph, diff, libraries)
    merged = traced_graph(repo_root, base, head, graph, diff)
    changed = [f.path for f in parse_diff(diff)]
    meta = _default_meta(repo_root, head, changed)
    found, notes = review_change(session, diff, units, lookup, report, meta) if paths else ([], [])
    notes = list(graph.not_checked) + notes + [f'AI review: not shown: {name} ({why})' for name, why in not_shown]
    findings = [_as_finding(item) for item in found]
    for finding, item in zip(findings, found):
        finding.evidence = 'sources: ' + ', '.join(item['sources'])
    traced = {'languages': list(tracers.languages_of(paths)), 'functions': len(merged.functions), 'units': len(units),
              'units_with_callers': sum(bool(u.callers) for u in units), 'units_with_tests': sum(bool(u.tests) for u in units)}
    return findings, {**session.usage, **traced, 'stages': session.stages, 'log': session.log}, notes + sorted(libraries.failures)


def run_ai_review(repo_root: Path, base: str, head: str, mode: str, model: str = 'sonnet',
                  engine: str = 'claude-cli', report: str = '') -> Tuple[List[Finding], Dict[str, Any], List[str]]:
    """(findings, usage, notes). The material is read from the working tree, so check out `head` first"""
    diff, _, _ = withhold_secret_files(get_range_diff_text(Path(repo_root), base, head), '')
    if mode == 'harness':
        return _run_harness(Path(repo_root), base, head, diff, Session(engine, model), report)
    notes: List[str] = []
    if len(diff) > _MAXIMUM_DIFF_CHARS:
        notes.append(f'AI review: the diff was cut at {_MAXIMUM_DIFF_CHARS} characters')
        diff = diff[:_MAXIMUM_DIFF_CHARS]
    paths = [f.path for f in parse_diff(diff) if not f.is_deleted]
    material, fetch, libraries, traced = None, None, None, {}
    language = _language_of(paths)
    if mode != 'diff' and language:
        graph = tracers.build_graph(Path(repo_root), language)
        notes += graph.not_checked
        is_deep = mode == 'deep'
        material = collect(repo_root, diff, graph, _DEEP_DEPTH if is_deep else 1,
                           _DEEP_BUDGET_CHARS if is_deep else _CONTEXT_BUDGET_CHARS, base=base, head=head)
        traced = {'functions': len(graph.functions), 'graph_calls': len(graph.calls),
                  'followed_calls': sum(c.certainty != 'uncertain' for c in graph.calls)}
        if is_deep:
            libraries = _libraries_of(Path(repo_root), paths)

            shown = set(material.shown)  # what every suspicion already has

            def fetch(requests: List[str]) -> Tuple[str, Dict[str, str]]:
                return answer(material, libraries, requests, shown)
    session = Session(engine, model)
    text = material.text() if material else ''
    if not paths:
        found = []
    elif mode == 'deep':
        found = find_bugs_deeply(session, diff, text, fetch or (lambda requests: ('', {})))
    else:
        found = find_bugs(session, diff, text)
    notes += sorted(libraries.failures) if libraries else []
    findings = [_as_finding(item) for item in found if item.get('file') in paths or (material and item.get('file') in
                                                                  {material.graph.functions[i].file for i in material.shown})]
    usage = {**session.usage, **traced, 'material_chars': material.used if material else 0,
             'log': session.log}
    return findings, usage, notes
