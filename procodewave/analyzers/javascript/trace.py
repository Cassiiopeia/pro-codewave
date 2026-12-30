"""Call graph of a JavaScript or TypeScript repository with its entry points

Entry points: Express routes, Next.js pages, route handlers and server actions, React components and hooks.
"""
from pathlib import Path
from typing import Dict, List, Tuple

from procodewave.core.callgraph import CallGraph, EntryPoint
from procodewave.engines import typescript
from procodewave.engines.typescript_install import VERSION


def _entry_points(facts: List[Dict[str, str]]) -> List[EntryPoint]:
    """One per (function, kind, label), in the order the files were read"""
    unique = dict.fromkeys((f['function'], f['kind'], f['label']) for f in facts if f['record'] == 'entry')
    return [EntryPoint(function, kind, label) for function, kind, label in unique]


def trace_with_facts(repo_root: Path) -> Tuple[CallGraph, List[Dict[str, str]]]:
    """(graph, rule facts). Never raises: a failure is an empty graph that says so in `not_checked`"""
    try:
        graph, facts = typescript.export_project(repo_root)
        graph.entry_points = _entry_points(facts)
    except Exception as error:  # noqa: BLE001 - a repository must not stop the review
        return CallGraph(engine=f'typescript {VERSION}', language='javascript',
                         not_checked=[f'calls were not traced (javascript): {type(error).__name__}']), []
    return graph, [f for f in facts if f['record'] == 'fact']


def trace(repo_root: Path) -> CallGraph:
    return trace_with_facts(repo_root)[0]
