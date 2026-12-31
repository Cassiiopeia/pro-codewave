"""Review pipeline: scope -> profile -> analyzers -> (optional LLM) -> report."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from procodewave import __version__, llm_api, llm_copilot
from procodewave.engine_table import API_ENGINE, ENGINES
from procodewave.code_reader import CodeReader
from procodewave.llm_read import STAGED, WORKING, write_copy
from procodewave.llm_cli import recording_runner
from procodewave.i18n import t
from procodewave.core.diffutil import DiffFile, make_excluder, parse_diff
from procodewave.core.analyzer_runner import run_analyzers
from procodewave.core.finding import SEVERITY_ORDER, Finding, severity_rank, lower_test_findings
from procodewave.core.report_view import build_report_md, render_terminal
from procodewave.core.profile import Profile, resolve_profile
from procodewave.core.redact import Redactor
from procodewave.core.settings import load_effective_settings
from procodewave.core.trust import is_outside_repository

_SARIF_LEVEL = {'critical': 'error', 'high': 'error', 'medium': 'warning', 'low': 'note', 'info': 'note'}
_SECURITY_SCORE = {'critical': '9.5', 'high': '8.0', 'medium': '5.5', 'low': '3.0', 'info': '0.1'}
_EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbb4d33'  # git's empty tree object


@dataclass
class ReviewResult:
    findings: List[Finding]
    notes: List[str]
    profile_name: str
    changed_files: List[str]
    report_md: str
    llm: Optional[dict] = None
    fail_on: str = 'none'
    label: str = ''
    failed_analyzers: List[str] = field(default_factory=list)  # failed to load or run (not merely skipped)

    def to_terminal(self, is_colored: bool = True) -> str:
        return render_terminal(self.label, self.profile_name, self.changed_files, self.findings, self.notes, is_colored,
                               is_incomplete=bool(self.failed_analyzers))

    def count(self, min_severity: str = 'info') -> int:
        floor = severity_rank(min_severity)
        return sum(1 for f in self.findings if severity_rank(f.severity) >= floor)

    def to_sarif(self) -> dict:
        rules: Dict[str, dict] = {}
        results: List[dict] = []
        for f in self.findings:
            sev = f.severity if f.severity in SEVERITY_ORDER else 'medium'
            if f.rule_id not in rules:
                props: Dict[str, Any] = {'category': f.category}
                if f.category == 'security':
                    props['security-severity'] = _SECURITY_SCORE[sev]
                rules[f.rule_id] = {'id': f.rule_id, 'name': f.rule_id, 'shortDescription': {'text': f.message[:120] or f.rule_id},
                                    'defaultConfiguration': {'level': _SARIF_LEVEL[sev]}, 'properties': props}
            res: Dict[str, Any] = {
                'ruleId': f.rule_id, 'partialFingerprints': {'procodewave/v1': f.fingerprint}, 'level': _SARIF_LEVEL[sev], 'message': {'text': f.message or f.rule_id},
                'properties': {'analyzer': f.analyzer, 'category': f.category, 'severity': sev},
            }
            if f.file:
                phys: Dict[str, Any] = {'artifactLocation': {'uri': f.file.replace('\\', '/')}}
                if f.line > 0:
                    region: Dict[str, Any] = {'startLine': f.line}
                    if f.end_line > f.line:
                        region['endLine'] = f.end_line
                    if f.evidence:
                        region['snippet'] = {'text': f.evidence}
                    phys['region'] = region
                res['locations'] = [{'physicalLocation': phys}]
            results.append(res)
        return {
            '$schema': 'https://json.schemastore.org/sarif-2.1.0.json', 'version': '2.1.0',
            'runs': [{'tool': {'driver': {'name': 'procodewave', 'version': __version__,
                                           'informationUri': 'https://github.com/Cassiiopeia/pro-codewave',
                                           'rules': list(rules.values())}},
                      'results': results}],
        }


# Scope (diff and file selection)

def _git(repo_root: Path, *args: str) -> str:
    from procodewave.git_command import run_git
    r = run_git(repo_root, list(args))
    return r.stdout.strip() if r.returncode == 0 else ''


def default_base(repo_root: Path, head: str = 'HEAD') -> str:
    """Default branch of origin (or main/master); skips candidates equal to head. Last resort HEAD~1."""
    head_rev = _git(repo_root, 'rev-parse', '--verify', head)
    cands: List[str] = []
    sym = _git(repo_root, 'symbolic-ref', '--quiet', 'refs/remotes/origin/HEAD')
    if sym:
        cands.append(sym.replace('refs/remotes/', '', 1))
    cands += ['origin/main', 'origin/master', 'main', 'master']
    for c in cands:
        rev = _git(repo_root, 'rev-parse', '--verify', '--quiet', c)
        if rev and rev != head_rev:
            return c
    if _git(repo_root, 'rev-parse', '--verify', '--quiet', head + '~1'):
        return head + '~1'
    return _EMPTY_TREE


def _llm_key(provider: str, opts: Dict[str, Any]) -> str:
    if opts.get('api_key'):
        return str(opts['api_key'])
    k = os.environ.get('PROCODEWAVE_LLM_API_KEY', '') or os.environ.get(str(opts.get('api_key_env') or ''), '')
    if k:
        return k
    return os.environ.get('OPENAI_API_KEY' if llm_api.provider_name(provider) == 'openai' else 'ANTHROPIC_API_KEY', '')


def _default_meta(repo_root: Path, head: str, files: List[str]) -> Dict[str, Any]:
    return {
        'repo': repo_root.name, 'branch': _git(repo_root, 'rev-parse', '--abbrev-ref', 'HEAD'),
        'sha': _git(repo_root, 'rev-parse', head), 'subject': _git(repo_root, 'log', '-1', '--format=%s', head),
        'author': _git(repo_root, 'log', '-1', '--format=%an <%ae>', head), 'changed_files': files,
    }


# Findings (dedup, ordering)

def dedup(findings: List[Finding]) -> List[Finding]:
    """One finding per (file, line, rule_id); keeps the most severe. Sorted by severity desc, file, line."""
    best: Dict[Tuple[str, int, str], Finding] = {}
    for f in findings:
        key = (f.file, f.line, f.rule_id)
        cur = best.get(key)
        if cur is None or severity_rank(f.severity) > severity_rank(cur.severity):
            best[key] = f
    return sorted(best.values(), key=lambda f: (-severity_rank(f.severity), f.file, f.line, f.rule_id))


# Run (the review pipeline)

def _collect_diff(repo_root: Path, base: Optional[str], head: str, is_staged: bool, is_working_tree: bool,
                  data: Dict[str, Any]) -> Tuple[str, str, Optional[str], Optional[str]]:
    """Review target > (diff, label, base, commit)"""
    from procodewave.diff_reader import get_diff_text, get_range_diff_text

    if is_staged:
        return get_diff_text(repo_root, 'staged'), 'staged', base, None
    if is_working_tree:
        return get_diff_text(repo_root, 'pre-commit'), 'working tree', base, None
    base = base or (str(data['base']) if data.get('base') else '') or default_base(repo_root, head)
    return get_range_diff_text(repo_root, base, head), f'{base}...{head}', base, head


def _redactor_for(repo_root: Path, diff: str, changed: List[str], commit_hash: Optional[str]) -> Redactor:
    """Learns from the diff and the whole changed files: linters also report unchanged lines"""
    from procodewave.repository_files import read_repository_lines

    return Redactor([diff] + ['\n'.join(read_repository_lines(repo_root, path, commit_hash)) for path in changed])


def _group_by_profile(profile: Profile, changed: List[str]) -> List[Tuple[Profile, List[str]]]:
    """Longest matching `paths:` prefix wins, the rest belongs to the root profile"""
    groups: List[Tuple[Profile, List[str]]] = []
    assigned: set = set()
    for prefix, sub in profile.paths:
        mine = [f for f in changed if f not in assigned and (f == prefix or f.startswith(prefix + '/'))]
        if mine:
            groups.append((sub, mine))
            assigned.update(mine)
    rest = [f for f in changed if f not in assigned]
    if rest or not groups:
        groups.append((profile, rest))
    return groups


def _optional_cache_dir(repo_root: Path) -> Optional[Path]:
    from procodewave.repository import get_repository_cache_dir
    try:
        return get_repository_cache_dir(repo_root)
    except Exception:  # noqa: BLE001 - cache location is optional
        return None


def run_review(repo_root: Path, base: Optional[str], head: str = 'HEAD', *, is_staged: bool = False,
               is_working_tree: bool = False, profile_path: Optional[str] = None, should_use_llm: bool = False,
               llm_opts: Optional[dict] = None, meta: Optional[dict] = None, link_base: str = '',
               is_config_trusted: bool = False) -> ReviewResult:
    """Review a git range (base...head), the staged changes, or the working tree (uncommitted vs HEAD)."""
    # settings, diff, changed files
    repo_root = Path(repo_root)
    data, sources, notes = load_effective_settings(repo_root, profile_path, is_config_trusted)
    source = sources[-1] if sources else ''
    diff, label, base, commit_hash = _collect_diff(repo_root, base, head, is_staged, is_working_tree, data)

    all_files = parse_diff(diff)
    excluded = make_excluder(data.get('exclude') or ([data['exclude']] if isinstance(data.get('exclude'), str) else []))
    live: List[DiffFile] = [f for f in all_files if not f.is_deleted and not excluded(f.path)
                            and not is_outside_repository(repo_root / f.path, repo_root)]
    changed = [f.path for f in live]
    diff = ''.join(f.text for f in all_files if not excluded(f.path))
    profile: Profile = resolve_profile(repo_root, changed, data=data, source=source, notes=notes)
    notes = profile.notes

    cache_dir = _optional_cache_dir(repo_root)

    # static analyzers
    extras: Dict[str, str] = {}
    is_range = not (is_staged or is_working_tree)
    context = dict(repo_root=repo_root, base=base if is_range else None, head=head if is_range else None,
                   cache_dir=cache_dir, is_trusted=is_config_trusted, commit_hash=commit_hash,
                   target_label=label, extras=extras)
    found, used_names, failed = run_analyzers(_group_by_profile(profile, changed), diff, all_files, context, notes)
    # secrets of the reviewed code are hidden here, once, for every output and for the LLM
    redactor = _redactor_for(repo_root, diff, changed, commit_hash)
    findings = redactor.clean_findings(lower_test_findings(dedup(found)))
    notes[:] = redactor.clean_any(notes)
    extras.update(redactor.clean_any(extras))
    profile_name = '+'.join(used_names) if used_names else profile.name

    def render() -> str:
        return redactor.clean(build_report_md(label, profile_name, changed, findings, redactor.clean_any(notes), extras,
                                              link_base, is_incomplete=bool(failed)))

    report_md = render()
    llm: Optional[dict] = None
    if should_use_llm:
        opts = {**profile.llm, **(llm_opts or {})}
        source = STAGED if is_staged else WORKING if is_working_tree else head
        llm, report_md = _add_llm_review(repo_root, head, redactor.clean(diff), changed, meta, opts, notes, render,
                                         source)
        llm, report_md = redactor.clean_any(llm), redactor.clean(report_md)
    notes[:] = redactor.clean_any(notes)

    return ReviewResult(findings=findings, notes=notes, profile_name=profile_name, changed_files=changed,
                        report_md=report_md, llm=llm, fail_on=profile.fail_on, label=label, failed_analyzers=failed)


def _add_llm_review(repo_root: Path, head: str, diff: str, changed: List[str], meta: Optional[dict],
                    opts: Dict[str, Any], notes: List[str],
                    render: Callable[[], str], source: str) -> Tuple[Optional[dict], str]:
    """Static report > LLM review; falls back to the static report with a note"""
    provider = str(opts.get('provider') or 'anthropic')
    engine = str(opts.get('engine') or API_ENGINE)
    spec = ENGINES.get(engine)
    # CLI engines use the logged-in tool, so no API key is needed
    key = _llm_key(provider, opts) if engine == API_ENGINE and provider != 'none' else ''
    base_url = str(opts.get('base_url') or '')
    if engine == API_ENGINE and (provider == 'none' or not llm_api.is_reachable(key, base_url)):
        notes.append(t('LLM review skipped: provider is none or there is no API key (static results only)'))
        if provider != 'none':
            notes.append(t(spec.sign_in))
        return None, render()

    cli_runner = None
    failures: list = []
    # an engine that bills an organization or may not see fork code asks first (Copilot today)
    if spec and (spec.is_billed_to_organization or not spec.can_run_on_fork_pull_requests):
        reason = llm_copilot.skip_reason()
        if reason:
            notes.append(reason)
            return None, render()
        cli_runner = recording_runner(failures)

    from procodewave.llm_review import review_commit
    m = dict(_default_meta(repo_root, head or 'HEAD', changed))
    m.update(meta or {})
    m.setdefault('changed_files', changed)
    static_md = render()
    # off unless the user turned it on: much more of the code goes to the model than the diff
    # the environment variable (the action's `read-code` input) wins over the user setting
    asked = os.environ.get('PROCODEWAVE_READ_CODE', '').strip().lower()
    is_reading = asked == 'true' if asked in ('true', 'false') else opts.get('read_code') is True
    code_copy = partial(write_copy, repo_root, source) if is_reading else None
    code_reader = partial(CodeReader, repo_root, source) if is_reading else None
    llm = review_commit(diff, static_md, m, provider=provider, model=str(opts.get('model') or ''),
                        api_key=key, base_url=base_url,
                        max_diff_chars=int(opts.get('max_diff_chars') or 120000),
                        engine=engine, repo_root=str(repo_root), cli_runner=cli_runner,
                        effort=str(opts.get('effort') or ''), code_copy=code_copy,
                        code_reader=code_reader)
    if llm.get('llm_used'):
        return llm, str(llm.get('markdown') or static_md)
    notes.append(t('LLM call failed; static results only'))
    notes.append(str(llm.get('failure_reason') or ''))
    notes.extend(llm_copilot.failure_note(f.exit_code, f.error_output) for f in failures)
    return llm, render()
