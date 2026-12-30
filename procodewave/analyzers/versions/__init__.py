"""Version rules: the version in use + an officially documented change + a call of ours that matches it.

One of the three unknown => nothing is reported.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from procodewave.analyzers.base import Analyzer, AnalyzerContext
from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.i18n import t

from .python_calls import Loader, Module, find_broken_calls
from .resolve import Version, Versions

CATALOG_PATH = Path(__file__).with_name('catalog.json')
_MAX_SOURCE_CHARS = 1_000_000


def load_catalog() -> List[dict]:
    return json.loads(CATALOG_PATH.read_text(encoding='utf-8'))['rules']


def _parse(versions: Versions, path: str, load: Loader) -> Optional[Module]:
    source = '\n'.join(versions.read(path))
    if not source or len(source) > _MAX_SOURCE_CHARS:
        return None
    try:
        return Module(source, path, load)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _find_version(versions: Versions, rule: dict, source_file: str) -> Optional[Version]:
    if 'image' in rule:
        if rule.get('setting') and versions.is_setting_disabled(rule['setting']):
            return None
        return versions.find_server(rule['image'])
    return versions.find_package(source_file, rule['package'])


class VersionRulesAnalyzer(Analyzer):
    name = 'version-rules'

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        rules = load_catalog()
        versions = Versions(ctx.repo_root, ctx.commit_hash)
        parsed: Dict[str, Optional[Module]] = {}

        def load(path: str) -> Optional[Module]:
            if path not in parsed:
                parsed[path] = _parse(versions, path, load)
            return parsed[path]

        findings: List[Finding] = []
        for changed in parse_diff(ctx.diff_text):
            if changed.is_deleted or not changed.path.endswith('.py') or not changed.added:
                continue
            findings += self._check_file(versions, rules, changed.path, {number for number, _ in changed.added}, load)
        return findings

    def _check_file(self, versions: Versions, rules: List[dict], path: str, added: set,
                    load: Loader) -> List[Finding]:
        module = load(path)
        if module is None:
            return []
        lines = versions.read(path)
        findings: List[Finding] = []
        for rule in rules:
            spans = [span for span in find_broken_calls(module, rule['check'])
                     if added.intersection(range(span[0], span[1] + 1))]
            if not spans:
                continue
            version = _find_version(versions, rule, path)
            if version is None or not version.is_at_least(rule['changed_in']):
                continue
            for first, _ in spans:
                findings.append(Finding(
                    rule_id='version.' + rule['id'], severity=rule['severity'], category='defect',
                    file=path, line=first, evidence=lines[first - 1].strip()[:200], analyzer=self.name,
                    message=t('{name} {version} ({file}:{line}). Changed in {changed}: {what} Source: {url}',
                              name=rule.get('image') or rule['package'], version=version.text,
                              file=version.file, line=version.line, changed=rule['changed_in'],
                              what=t(rule['message']), url=rule['url'])))
        return findings
