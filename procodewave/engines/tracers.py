"""Which tracer reads which language. Every tracer returns the same call graph and says in `not_checked` why
it could not"""
from functools import partial
from pathlib import Path
from typing import Callable, Dict, Iterable, Tuple

from procodewave.core.callgraph import CallGraph
from procodewave.engines import dart, joern, roslyn, typescript

# language > (file suffixes, tracer). C# and JavaScript use their compiler engines, not Joern
TRACERS: Dict[str, Tuple[Tuple[str, ...], Callable[[Path], CallGraph]]] = {
    **{language: (joern.LANGUAGES[language][1], partial(joern.build_call_graph, language=language))
       for language in ('python', 'java', 'kotlin', 'c')},
    'csharp': (('.cs',), roslyn.build_call_graph),
    'javascript': (typescript.SUFFIXES, typescript.build_call_graph),
    'dart': (('.dart',), partial(dart.build_call_graph, is_reading_tests=True)),  # tests show what is expected
}


def suffixes_of(language: str) -> Tuple[str, ...]:
    return TRACERS[language][0]


def traced_suffixes() -> Tuple[str, ...]:
    return tuple(suffix for suffixes, _ in TRACERS.values() for suffix in suffixes)


def languages_of(paths: Iterable[str]) -> Dict[str, int]:
    """Traced language > how many of the paths are written in it, most first"""
    paths = list(paths)
    counts = {language: sum(path.endswith(suffixes) for path in paths) for language, (suffixes, _) in TRACERS.items()}
    return {language: count for language, count in sorted(counts.items(), key=lambda item: -item[1]) if count}


def build_graph(repo_root: Path, language: str) -> CallGraph:
    return TRACERS[language][1](repo_root)
