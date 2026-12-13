"""Review pipeline: scope -> profile -> analyzers -> (optional LLM) -> report."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from procodewave import __version__
from procodewave.i18n import t
from procodewave.core.diffutil import DiffFile, filter_diff, make_excluder, parse_diff
from procodewave.core.finding import SEVERITY_ORDER, Finding, severity_rank, lower_test_findings
from procodewave.core.report_view import build_report_md, render_terminal
from procodewave.core.profile import Profile, resolve_profile
from procodewave.core.settings import load_effective_settings
from procodewave.core.trust import is_outside_repo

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


# ---------------------------------------------------------------- scope

def _git(repo_root: Path, *args: str) -> str:
    from procodewave.git_ops import run_git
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
    return os.environ.get('OPENAI_API_KEY' if provider == 'openai' else 'ANTHROPIC_API_KEY', '')


def _default_meta(repo_root: Path, head: str, files: List[str]) -> Dict[str, Any]:
    return {
        'repo': repo_root.name, 'branch': _git(repo_root, 'rev-parse', '--abbrev-ref', 'HEAD'),
        'sha': _git(repo_root, 'rev-parse', head), 'subject': _git(repo_root, 'log', '-1', '--format=%s', head),
        'author': _git(repo_root, 'log', '-1', '--format=%an <%ae>', head), 'changed_files': files,
    }


# ---------------------------------------------------------------- findings

def dedup(findings: List[Finding]) -> List[Finding]:
    """One finding per (file, line, rule_id); keeps the most severe. Sorted by severity desc, file, line."""
    best: Dict[Tuple[str, int, str], Finding] = {}
    for f in findings:
        key = (f.file, f.line, f.rule_id)
        cur = best.get(key)
        if cur is None or severity_rank(f.severity) > severity_rank(cur.severity):
            best[key] = f
    return sorted(best.values(), key=lambda f: (-severity_rank(f.severity), f.file, f.line, f.rule_id))


# ---------------------------------------------------------------- run

def run_review(repo_root: Path, base: Optional[str], head: str = 'HEAD', *, staged: bool = False,
               working: bool = False, profile_path: Optional[str] = None, use_llm: bool = False,
               llm_opts: Optional[dict] = None, meta: Optional[dict] = None, link_base: str = '',
               trust_repo_config: bool = False) -> ReviewResult:
    """Review a git range (base...head), the staged changes, or the working tree (uncommitted vs HEAD)."""
    from procodewave.analyzers import get_analyzer
    from procodewave.analyzers.base import AnalyzerContext, AnalyzerSkipped
    from procodewave.git_ops import get_diff_text, get_range_diff_text, get_repo_cache_dir

    repo_root = Path(repo_root)
    data, sources, notes = load_effective_settings(repo_root, profile_path, trust_repo_config)
    source = sources[-1] if sources else ''

    commit_hash: Optional[str] = None
    if staged:
        diff, label = get_diff_text(repo_root, 'staged'), 'staged'
    elif working:
        diff, label = get_diff_text(repo_root, 'pre-commit'), 'working tree'
    else:
        base = base or (str(data['base']) if data.get('base') else '') or default_base(repo_root, head)
        diff, label, commit_hash = get_range_diff_text(repo_root, base, head), f'{base}...{head}', head

    all_files = parse_diff(diff)
    excluded = make_excluder(data.get('exclude') or ([data['exclude']] if isinstance(data.get('exclude'), str) else []))
    live: List[DiffFile] = [f for f in all_files if not f.deleted and not excluded(f.path)
                            and not is_outside_repo(repo_root / f.path, repo_root)]
    changed = [f.path for f in live]
    diff = ''.join(f.text for f in all_files if not excluded(f.path))
    profile: Profile = resolve_profile(repo_root, changed, data=data, source=source, notes=notes)
    notes = profile.notes

    try:
        cache_dir: Optional[Path] = get_repo_cache_dir(repo_root)
    except Exception:  # noqa: BLE001 - cache location is optional
        cache_dir = None

    # partition files: longest matching `paths:` prefix wins, rest belongs to the root profile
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

    findings: List[Finding] = []
    extras: Dict[str, str] = {}
    used_names: List[str] = []
    failed: List[str] = []
    for prof, files in groups:
        if not files:
            continue
        if prof.name not in used_names:
            used_names.append(prof.name)
        gdiff = diff if len(groups) == 1 else filter_diff(all_files, set(files))
        for name, opts in prof.analyzers:
            try:
                an = get_analyzer(name)
            except Exception as e:  # noqa: BLE001 - broken plugin must not kill the review
                failed.append(name)
                notes.append(t('Analyzer `{name}` failed to load: {error}', name=name,
                               error=f'{type(e).__name__}: {e}'))
                continue
            if an is None:
                notes.append(t('Unknown analyzer `{name}`; skipped', name=name))
                continue
            try:
                if not an.applies(prof, files):
                    continue
                ctx = AnalyzerContext(repo_root=repo_root, base=None if (staged or working) else base,
                                      head=None if (staged or working) else head, diff_text=gdiff,
                                      changed_files=files, options=dict(opts), cache_dir=cache_dir,
                                      is_trusted=trust_repo_config,
                                      commit_hash=commit_hash, target_label=label, extras=extras)
                for f in an.run(ctx) or []:
                    if not f.analyzer:
                        f.analyzer = name
                    findings.append(f)
            except AnalyzerSkipped as e:
                notes.append(str(e))
            except Exception as e:  # noqa: BLE001 - one analyzer failing must not hide the others
                failed.append(name)
                notes.append(t('Analyzer `{name}` failed: {error}', name=name, error=f'{type(e).__name__}: {e}'))
    findings = lower_test_findings(dedup(findings))
    profile_name = '+'.join(used_names) if used_names else profile.name

    def render() -> str:
        return build_report_md(label, profile_name, changed, findings, notes, extras, link_base,
                               is_incomplete=bool(failed))

    report_md = render()
    llm: Optional[dict] = None
    if use_llm:
        opts = {**profile.llm, **(llm_opts or {})}
        provider = str(opts.get('provider') or 'anthropic')
        engine = str(opts.get('engine') or 'api')
        # CLI engines use the logged-in tool, so no API key is needed
        key = _llm_key(provider, opts) if engine == 'api' and provider != 'none' else ''
        if engine == 'api' and not key:
            notes.append(t('LLM review skipped: provider is none or there is no API key (static results only)'))
            report_md = render()
        else:
            from procodewave.llm_review import review_commit
            m = dict(_default_meta(repo_root, head or 'HEAD', changed))
            m.update(meta or {})
            m.setdefault('changed_files', changed)
            static_md = render()
            llm = review_commit(diff, static_md, m, provider=provider, model=str(opts.get('model') or ''),
                                api_key=key, base_url=str(opts.get('base_url') or ''),
                                max_diff_chars=int(opts.get('max_diff_chars') or 120000),
                                engine=engine, repo_root=str(repo_root))
            if llm.get('llm_used'):
                report_md = str(llm.get('markdown') or report_md)
            else:
                notes.append(t('LLM call failed; static results only'))
                report_md = render()

    return ReviewResult(findings=findings, notes=notes, profile_name=profile_name, changed_files=changed,
                        report_md=report_md, llm=llm, fail_on=profile.fail_on, label=label, failed_analyzers=failed)
