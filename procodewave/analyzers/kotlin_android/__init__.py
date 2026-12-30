"""Kotlin (Android): entry points for tracing and rules that read the manifest and several files"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.engines.joern import build_call_graph
from procodewave.git_command import run_git
from procodewave.i18n import t
from procodewave.joern_indexer import resolve_joern_bin
from procodewave.repository_files import iter_repository_files, read_repository_lines

from ..base import Analyzer, AnalyzerContext
from .mainthread import blocking_chains
from .manifest import MANIFEST_NAME
from .project import Project
from .rules import run_rules

# test, generated and vendored code is not reviewed
_SKIPPED_PATH = re.compile(r'(?:^|/)(?:build|generated|third_party|test|testFixtures|testDebug|[a-z]+[A-Za-z]*Test)/|Tests?\.kt$')
_MAX_FILES = 20000
_MAX_BYTES = 1_000_000


def _list_files(repo_root: Path, commit_hash: Optional[str]) -> List[str]:
    if commit_hash:
        result = run_git(repo_root, ['ls-tree', '-r', '--name-only', commit_hash])
        if result.returncode == 0:
            return result.stdout.splitlines()
    return [p.relative_to(repo_root).as_posix()
            for p in iter_repository_files(repo_root, ('.kt', MANIFEST_NAME))]


def load_project(repo_root: Path, commit_hash: Optional[str] = None) -> Tuple[Project, bool]:
    """(project, is Android): Kotlin sources and manifests at the reviewed commit"""
    files: Dict[str, str] = {}
    manifests: Dict[str, str] = {}
    for path in _list_files(repo_root, commit_hash)[:_MAX_FILES]:
        is_manifest = path.endswith('/' + MANIFEST_NAME) or path == MANIFEST_NAME
        if (not is_manifest and not path.endswith('.kt')) or _SKIPPED_PATH.search(path):
            continue
        text = '\n'.join(read_repository_lines(repo_root, path, commit_hash))
        if len(text) <= _MAX_BYTES:
            (manifests if is_manifest else files)[path] = text
    return Project(files, manifests), bool(manifests)


def _is_checked_out(ctx: AnalyzerContext) -> bool:
    """The engine reads the working tree, so it only fits a review of what is checked out"""
    if not ctx.commit_hash:
        return True
    head = run_git(ctx.repo_root, ['rev-parse', 'HEAD', ctx.commit_hash + '^{commit}']).stdout.split()
    return len(head) == 2 and head[0] == head[1]


def _cross_file_findings(ctx: AnalyzerContext, project: Project, added: Dict[str, set]) -> List[Finding]:
    """Blocking chains that a changed line is part of"""
    if not any(f in project.sources for f in ctx.changed_files):
        return []
    if not resolve_joern_bin() or not _is_checked_out(ctx):
        ctx.extras['kotlin-android'] = t('Calls across Kotlin files were not traced: Joern is not installed or the '
                                         'reviewed commit is not checked out')
        return []
    graph = build_call_graph(ctx.repo_root, 'kotlin')
    if graph.not_checked:
        ctx.extras['kotlin-android'] = '; '.join(graph.not_checked)
    findings = []
    for chain in blocking_chains(graph, project):
        changed = next((p for p in chain.places if p[1] in added.get(p[0], set())), None)
        if changed:
            findings.append(Finding(
                rule_id='android.main-thread-blocking-call', severity='low', category='defect', file=changed[0],
                line=changed[1], message=t(chain.message, **dict(chain.values, work=t(chain.values['work']))),
                evidence=project.sources[changed[0]].line_text(changed[1]), analyzer=KotlinAndroidAnalyzer.name))
    return findings


class KotlinAndroidAnalyzer(Analyzer):
    name = 'kotlin-android'

    def applies(self, profile, changed_files: Sequence[str]) -> bool:
        return any(f.endswith(('.kt', MANIFEST_NAME)) for f in changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        project, is_android = load_project(ctx.repo_root, ctx.commit_hash)
        if not is_android:
            return []
        added = {f.path: {number for number, _ in f.added} for f in parse_diff(ctx.diff_text)}
        paths = [f for f in ctx.changed_files if f in project.sources]
        # a manifest change can expose a component whose code did not change
        changed_manifests = {f for f in ctx.changed_files if f.endswith(MANIFEST_NAME)}
        for component in project.components:
            found = project.find_class(component) if component.file in changed_manifests else None
            if found and component.line in added.get(component.file, set()):
                paths.append(found[0].path)
                added.setdefault(found[0].path, set()).update(range(1, found[0].text.count('\n') + 2))
        findings = []
        for hit in run_rules(project, list(dict.fromkeys(paths))):
            if hit.line not in added.get(hit.file, set()):
                continue
            findings.append(Finding(
                rule_id=hit.rule_id, severity=hit.severity, category=hit.category, file=hit.file, line=hit.line,
                message=t(hit.message, **hit.values), evidence=project.sources[hit.file].line_text(hit.line),
                analyzer=self.name))
        return findings + _cross_file_findings(ctx, project, added)
