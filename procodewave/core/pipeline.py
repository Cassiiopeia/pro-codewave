"""Review pipeline: scope -> profile -> analyzers -> (optional LLM) -> report."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from procodewave import __version__
from procodewave.core.diffutil import DiffFile, filter_diff, make_excluder, parse_diff
from procodewave.core.finding import SEVERITY_ORDER, Finding, severity_rank
from procodewave.core.profile import Profile, resolve_profile
from procodewave.core.settings import load_effective_settings

_SARIF_LEVEL = {'critical': 'error', 'high': 'error', 'medium': 'warning', 'low': 'note', 'info': 'note'}
_SECURITY_SCORE = {'critical': '9.5', 'high': '8.0', 'medium': '5.5', 'low': '3.0', 'info': '0.1'}
_SEV_LABEL = {'critical': '치명', 'high': '높음', 'medium': '보통', 'low': '낮음', 'info': '참고'}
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


def findings_markdown(findings: List[Finding]) -> str:
    if not findings:
        return '탐지된 항목이 없습니다.\n'
    lines: List[str] = []
    nd = ns = 0
    for f in findings:
        if f.category == 'security':
            ns += 1
            lines.append(f'### [보안 주의 {ns}] {f.message}')
        else:
            nd += 1
            lines.append(f'### [결함 {nd}] {f.message}')
        loc = f'`{f.file}`' + (f' (line {f.line}' + (f'-{f.end_line}' if f.end_line > f.line else '') + ')' if f.line > 0 else '') if f.file else '(위치 미상)'
        lines.append(f'- **위치**: {loc}')
        lines.append(f'- **심각도**: {_SEV_LABEL.get(f.severity, f.severity)} / **분류**: {f.category} / **규칙**: `{f.rule_id}` ({f.analyzer})')
        if f.evidence:
            lines += ['```', f.evidence.replace('```', "'''"), '```']
        lines.append('')
    return '\n'.join(lines)


def _demote(md: str) -> str:
    return re.sub(r'(?m)^(#{1,4}) ', lambda m: '#' * (len(m.group(1)) + 2) + ' ', md)


def build_report_md(label: str, profile_name: str, files: List[str], findings: List[Finding],
                    notes: List[str], extras: Dict[str, str]) -> str:
    out = ['## 1. 변경 요약 및 영향 범위', f'- **리뷰 범위**: `{label}`', f'- **프로파일**: `{profile_name}`',
           f"- **변경 파일 ({len(files)}개)**: " + (', '.join(f'`{f}`' for f in files[:20]) or '(없음)')
           + (f' 외 {len(files) - 20}개' if len(files) > 20 else '')]
    if findings:
        by = {s: sum(1 for f in findings if f.severity == s) for s in reversed(SEVERITY_ORDER)}
        out.append('- **탐지 건수**: ' + ', '.join(f'{_SEV_LABEL[s]} {n}' for s, n in by.items() if n))
    for n in notes:
        out.append(f'- 참고: {n}')
    out += ['', '---', '', '## 2. 사이드이펙트 및 결함 분석', '', findings_markdown(findings)]
    for name, md in extras.items():
        out += [f'<details><summary>{name} 분석기 상세</summary>', '', _demote(md), '', '</details>', '']
    return '\n'.join(out).rstrip() + '\n'


# ---------------------------------------------------------------- run

def run_review(repo_root: Path, base: Optional[str], head: str = 'HEAD', *, staged: bool = False,
               working: bool = False, profile_path: Optional[str] = None, use_llm: bool = False,
               llm_opts: Optional[dict] = None, meta: Optional[dict] = None) -> ReviewResult:
    """Review a git range (base...head), the staged changes, or the working tree (uncommitted vs HEAD)."""
    from procodewave.analyzers import get_analyzer
    from procodewave.analyzers.base import AnalyzerContext, AnalyzerSkipped
    from procodewave.git_ops import get_diff_text, get_range_diff_text, get_repo_cache_dir

    repo_root = Path(repo_root)
    data, sources, notes = load_effective_settings(repo_root, profile_path)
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
    live: List[DiffFile] = [f for f in all_files if not f.deleted and not excluded(f.path)]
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
                notes.append(f'분석기 `{name}` 로드 실패: {type(e).__name__}: {e}')
                continue
            if an is None:
                notes.append(f'알 수 없는 분석기 `{name}` — 건너뜀')
                continue
            try:
                if not an.applies(prof, files):
                    continue
                ctx = AnalyzerContext(repo_root=repo_root, base=None if (staged or working) else base,
                                      head=None if (staged or working) else head, diff_text=gdiff,
                                      changed_files=files, options=dict(opts), cache_dir=cache_dir,
                                      commit_hash=commit_hash, target_label=label, extras=extras)
                for f in an.run(ctx) or []:
                    if not f.analyzer:
                        f.analyzer = name
                    findings.append(f)
            except AnalyzerSkipped as e:
                notes.append(str(e))
            except Exception as e:  # noqa: BLE001 - one analyzer failing must not hide the others
                notes.append(f'분석기 `{name}` 실패: {type(e).__name__}: {e}')
    findings = dedup(findings)
    profile_name = '+'.join(used_names) if used_names else profile.name

    report_md = build_report_md(label, profile_name, changed, findings, notes, extras)
    llm: Optional[dict] = None
    if use_llm:
        opts = {**profile.llm, **(llm_opts or {})}
        provider = str(opts.get('provider') or 'anthropic')
        engine = str(opts.get('engine') or 'api')
        # CLI 엔진은 로그인된 도구를 쓰므로 API 키 불필요
        key = _llm_key(provider, opts) if engine == 'api' and provider != 'none' else ''
        if engine == 'api' and not key:
            notes.append('LLM 리뷰 건너뜀: 프로바이더 none 이거나 API 키 없음 (정적 결과만 출력)')
            report_md = build_report_md(label, profile_name, changed, findings, notes, extras)
        else:
            from procodewave.llm_review import review_commit
            m = dict(_default_meta(repo_root, head or 'HEAD', changed))
            m.update(meta or {})
            m.setdefault('changed_files', changed)
            static_md = build_report_md(label, profile_name, changed, findings, notes, extras)
            llm = review_commit(diff, static_md, m, provider=provider, model=str(opts.get('model') or ''),
                                api_key=key, base_url=str(opts.get('base_url') or ''),
                                max_diff_chars=int(opts.get('max_diff_chars') or 120000),
                                engine=engine, repo_root=str(repo_root))
            if llm.get('llm_used'):
                report_md = str(llm.get('markdown') or report_md)
            else:
                notes.append('LLM 호출 실패 — 정적 결과만 출력')
                report_md = build_report_md(label, profile_name, changed, findings, notes, extras)

    return ReviewResult(findings=findings, notes=notes, profile_name=profile_name, changed_files=changed,
                        report_md=report_md, llm=llm, fail_on=profile.fail_on)
