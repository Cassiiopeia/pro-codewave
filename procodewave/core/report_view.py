"""리뷰 결과 화면: GitHub/파일용 Markdown, 터미널용 텍스트"""
import re
from pathlib import Path
from typing import Dict, List, Sequence
from urllib.parse import quote

from .finding import SEVERITY_ORDER, Finding, severity_rank
from .languages import FENCE_LANGUAGES

SEVERITY_LABELS = {'critical': '치명', 'high': '높음', 'medium': '보통', 'low': '낮음', 'info': '참고'}
SEVERITY_ICONS = {'critical': '🔴', 'high': '🟠', 'medium': '🟡', 'low': '🔵', 'info': '⚪'}
_ANSI_COLORS = {'critical': '1;31', 'high': '31', 'medium': '33', 'low': '36', 'info': '90'}
CATEGORY_LABELS = {'defect': '결함', 'security': '보안', 'sideeffect': '사이드이펙트', 'style': '스타일'}
# 이 심각도부터 코드를 펼쳐 둠
_OPEN_FROM = 'high'
# 한 묶음에서 코드를 보여 주는 최대 위치 수
_MAX_SNIPPETS = 3


def _short_label(label: str) -> str:
    # 40자 커밋 SHA > 7자 (범위 표시가 한 줄을 다 차지하는 문제)
    return re.sub(r'\b([0-9a-f]{7})[0-9a-f]{33}\b', r'\1', label)


def _text(text: str) -> str:
    return ' '.join(text.split()).replace('<', '&lt;')


def _group(findings: List[Finding]) -> List[List[Finding]]:
    """같은 규칙·같은 내용 > 한 묶음, 심각도 높은 순"""
    groups: Dict[tuple, List[Finding]] = {}
    for f in findings:
        groups.setdefault((f.severity, f.rule_id, f.message), []).append(f)
    return sorted(groups.values(), key=lambda g: -severity_rank(g[0].severity))


def _severity_counts(findings: List[Finding]) -> str:
    counts = [(level, sum(1 for f in findings if f.severity == level)) for level in reversed(SEVERITY_ORDER)]
    return ' · '.join(f'{SEVERITY_LABELS[level]} {count}' for level, count in counts if count)


def headline(findings: List[Finding], notes: Sequence[str] = ()) -> str:
    if not findings:
        # 분석기가 실패했으면 "문제 없음"이라고 말하지 않음
        is_incomplete = any(n.startswith('분석기 `') and ('실패' in n) for n in notes)
        return '⚠️ 일부 검사를 실행하지 못함 (지적 0건)' if is_incomplete else '✅ 지적 사항 없음'
    worst = max(findings, key=lambda f: severity_rank(f.severity)).severity
    verdict = '병합 전 확인 필요' if severity_rank(worst) >= severity_rank('high') else '검토 권장'
    return f'{SEVERITY_ICONS.get(worst, "⚪")} {verdict}: {len(findings)}건'


def _by_file(group: List[Finding]) -> Dict[str, List[Finding]]:
    files: Dict[str, List[Finding]] = {}
    for f in group:
        files.setdefault(f.file, []).append(f)
    return files


def _locations(group: List[Finding], link_base: str) -> List[str]:
    """파일마다 한 줄: 파일명 한 번 + 줄 번호별 링크 (링크 없으면 전체 경로)"""
    out = []
    for path, found in _by_file(group).items():
        numbered = [f for f in found if f.line > 0]
        if not path:
            out.append('`위치 미상`')
        elif link_base:
            url = f'{link_base}/{quote(path)}'
            links = ' · '.join(f'[{f.line}]({url}#L{f.line})' for f in numbered)
            out.append(f'`{Path(path).name}` {links}' if links else f'[`{Path(path).name}`]({url})')
        else:
            numbers = ', '.join(str(f.line) for f in numbered)
            out.append(f'`{path}:{numbers}`' if numbers else f'`{path}`')
    return out


def _group_summary(findings: List[Finding]) -> str:
    groups = len(_group(findings))
    return f' ({groups}종류)' if groups < len(findings) else ''


def _item(number: int, group: List[Finding], link_base: str) -> List[str]:
    first = group[0]
    count = f' · {len(group)}곳' if len(group) > 1 else ''
    lines = [f'**{number}. {SEVERITY_ICONS.get(first.severity, "⚪")} {_text(first.message)}**{count}  ',
             '  \n'.join(_locations(group, link_base)), '']
    snippets = [f for f in group if f.evidence][:_MAX_SNIPPETS]
    if not snippets:
        return lines
    is_open = ' open' if severity_rank(first.severity) >= severity_rank(_OPEN_FROM) else ''
    category = CATEGORY_LABELS.get(first.category, first.category)
    lines += [f'<details{is_open}><summary>코드 보기 · {category} · <code>{first.rule_id}</code></summary>', '']
    for f in snippets:
        lines += ['```' + FENCE_LANGUAGES.get(Path(f.file).suffix.lower(), ''),
                  f.evidence.replace('```', "'''"), '```', '']
    return lines + ['</details>', '']


def _folded(title: str, body: List[str]) -> List[str]:
    return [f'<details><summary>{title}</summary>', ''] + body + ['', '</details>', '']


def _demote(markdown: str) -> str:
    return re.sub(r'(?m)^(#{1,4}) ', lambda m: '#' * (len(m.group(1)) + 2) + ' ', markdown)


def build_report_md(label: str, profile_name: str, files: List[str], findings: List[Finding],
                    notes: List[str], extras: Dict[str, str], link_base: str = '') -> str:
    counts = f'{_severity_counts(findings)} · ' if findings else ''
    out = [f'### {headline(findings, notes)}{_group_summary(findings)}', '',
           f'{counts}파일 {len(files)}개 · `{_short_label(label)}` · `{profile_name}`', '']
    for number, group in enumerate(_group(findings), 1):
        out += _item(number, group, link_base)
    if files:
        out += _folded(f'📁 변경 파일 {len(files)}개', [f'- `{name}`' for name in files])
    if notes:
        out += _folded(f'ℹ️ 건너뛴 검사·안내 {len(notes)}건', [f'- {note}' for note in notes])
    for name, markdown in extras.items():
        out += _folded(f'🔎 {name} 영향 분석 상세', [_demote(markdown)])
    return '\n'.join(out).rstrip() + '\n'


def render_terminal(label: str, profile_name: str, files: List[str], findings: List[Finding],
                    notes: List[str], is_colored: bool = True) -> str:
    paint = (lambda code, text: f'\033[{code}m{text}\033[0m') if is_colored else (lambda code, text: text)
    summary = f'{_severity_counts(findings)} · ' if findings else ''
    out = ['', paint('1', f'ProCodeWave  {headline(findings, notes)}{_group_summary(findings)}'),
           paint('90', f'{summary}파일 {len(files)}개 · {_short_label(label)} · {profile_name}'), '']
    # 파일명이 겹칠 때만 전체 경로
    paths = {f.file for f in findings}
    names = [Path(p).name for p in paths]
    short = {p: Path(p).name if names.count(Path(p).name) == 1 else p for p in paths}
    for number, group in enumerate(_group(findings), 1):
        first = group[0]
        badge = paint(_ANSI_COLORS.get(first.severity, '0'), SEVERITY_LABELS.get(first.severity, first.severity))
        count = f'  ({len(group)}곳)' if len(group) > 1 else ''
        out.append(f'{number:>3}. {badge}  {paint("1", first.message.replace("`", ""))}{count}')
        for path, found in _by_file(group).items():
            numbers = ','.join(str(f.line) for f in found if f.line > 0)
            out.append(f'       {short[path] or "위치 미상"}:{numbers}'.rstrip(':'))
        if first.evidence:
            out.append(paint('2', '       │ ' + first.evidence.strip().splitlines()[0][:70]))
        out.append(paint('90', f'       {first.rule_id}'))
        out.append('')
    for note in notes:
        out.append(paint('90', f'  · {note}'))
    return '\n'.join(out).rstrip() + '\n'
