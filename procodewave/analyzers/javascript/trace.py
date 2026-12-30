"""Call graph of a JavaScript or TypeScript repository with its entry points

Entry points: Express routes, Next.js pages, route handlers and server actions, React components and hooks.
"""
from pathlib import Path
from typing import Dict, List

from procodewave.core.callgraph import CallGraph, EntryPoint
from procodewave.engines import typescript


def _entry_points(facts: List[Dict[str, str]]) -> List[EntryPoint]:
    """One per (function, kind, label), in the order the files were read"""
    unique = dict.fromkeys((f['function'], f['kind'], f['label']) for f in facts)
    return [EntryPoint(function, kind, label) for function, kind, label in unique]


def trace(repo_root: Path) -> CallGraph:
    graph, facts = typescript.export_project(repo_root)
    graph.entry_points = _entry_points(facts)
    return graph
