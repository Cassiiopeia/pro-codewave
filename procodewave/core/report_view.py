"""리뷰 결과 화면: GitHub/파일용 Markdown, 터미널용 텍스트"""
import re
from pathlib import Path
from typing import Dict, List

from .finding import SEVERITY_ORDER, Finding, severity_rank

SEVERITY_LABELS = {'critical': '치명', 'high': '높음', 'medium': '보통', 'low': '낮음', 'info': '참고'}
SEVERITY_ICONS = {'critical': '🔴', 'high': '🟠', 'medium': '🟡', 'low': '🔵', 'info': '⚪'}
_ANSI_COLORS = {'critical': '1;31', 'high': '31', 'medium': '33', 'low': '36', 'info': '90'}
CATEGORY_LABELS = {'defect': '결함', 'security': '보안', 'sideeffect': '사이드이펙트', 'style': '스타일'}
_FENCE_LANGUAGES = {'.java': 'java', '.py': 'python', '.js': 'js', '.ts': 'ts', '.xml': 'xml', '.jsp': 'jsp',
                    '.go': 'go', '.rs': 'rust', '.yml': 'yaml', '.yaml': 'yaml', '.sh': 'sh', '.sql': 'sql'}
# 이 심각도부터 상세를 펼쳐 둠
_OPEN_FROM = 'high'


def _location(finding: Finding) -> str:
    if not finding.file:
        return '위치 미상'
    return f'{finding.file}:{finding.line}' if finding.line > 0 else finding.file


def _cell(text: str) -> str:
    return ' '.join(text.split()).replace('|', '\\|').replace('<', '&lt;')


def _short_label(label: str) -> str:
    # 40자 커밋 SHA > 7자 (범위 표시가 한 줄을 다 차지하는 문제)
    return re.sub(r'\b([0-9a-f]{7})[0-9a-f]{33}\b', r'\1', label)


def headline(findings: List[Finding]) -> str:
    if not findings:
        return '✅ 지적 사항 없음'
    worst = max(findings, key=lambda f: severity_rank(f.severity)).severity
    verdict = '병합 전 확인 필요' if severity_rank(worst) >= severity_rank('high') else '검토 권장'
    return f'{SEVERITY_ICONS.get(worst, "⚪")} {verdict}: {len(findings)}건'


def _severity_table(findings: List[Finding]) -> List[str]:
    levels = list(reversed(SEVERITY_ORDER))[:4]
    counts = [str(sum(1 for f in findings if f.severity == level)) for level in levels]
    return ['| ' + ' | '.join(f'{SEVERITY_ICONS[l]} {SEVERITY_LABELS[l]}' for l in levels) + ' |',
            '|' + ':-:|' * len(levels), '| ' + ' | '.join(counts) + ' |']


def _summary_table(findings: List[Finding]) -> List[str]:
    rows = ['| # | 심각도 | 위치 | 내용 |', '|--:|:--|:--|:--|']
    for number, f in enumerate(findings, 1):
        rows.append(f'| {number} | {SEVERITY_ICONS.get(f.severity, "⚪")} {SEVERITY_LABELS.get(f.severity, f.severity)} '
                    f'| `{_location(f)}` | {_cell(f.message)} |')
    return rows


def _detail(number: int, f: Finding) -> List[str]:
    is_open = ' open' if severity_rank(f.severity) >= severity_rank(_OPEN_FROM) else ''
    lines = [f'<details{is_open}><summary>{SEVERITY_ICONS.get(f.severity, "⚪")} <b>{number}. {_cell(f.message)}</b></summary>', '',
             f'`{_location(f)}` · {CATEGORY_LABELS.get(f.category, f.category)} · 규칙 `{f.rule_id}`', '']
    if f.evidence:
        language = _FENCE_LANGUAGES.get(Path(f.file).suffix.lower(), '')
        lines += ['```' + language, f.evidence.replace('```', "'''"), '```', '']
    return lines + ['</details>', '']


def _folded(title: str, body: List[str]) -> List[str]:
    return [f'<details><summary>{title}</summary>', ''] + body + ['', '</details>', '']


def _demote(markdown: str) -> str:
    return re.sub(r'(?m)^(#{1,4}) ', lambda m: '#' * (len(m.group(1)) + 2) + ' ', markdown)


def build_report_md(label: str, profile_name: str, files: List[str], findings: List[Finding],
                    notes: List[str], extras: Dict[str, str]) -> str:
    out = [f'### {headline(findings)}', '',
           f'`{_short_label(label)}` · 프로파일 `{profile_name}` · 변경 파일 {len(files)}개', '']
    if findings:
        out += _severity_table(findings) + [''] + _summary_table(findings) + ['', '#### 상세', '']
        for number, finding in enumerate(findings, 1):
            out += _detail(number, finding)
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
    out = ['', paint('1', f'ProCodeWave  {headline(findings)}'),
           paint('90', f'{_short_label(label)} · {profile_name} · 파일 {len(files)}개'), '']
    for number, f in enumerate(findings, 1):
        badge = paint(_ANSI_COLORS.get(f.severity, '0'), SEVERITY_LABELS.get(f.severity, f.severity))
        out += [f'{number:>3}. {badge}  {f.message}', paint('90', f'       {_location(f)}  ({f.rule_id})')]
        if f.evidence:
            out.append(paint('2', '       │ ' + f.evidence.strip().splitlines()[0][:110]))
        out.append('')
    for note in notes:
        out.append(paint('90', f'  · {note}'))
    return '\n'.join(out).rstrip() + '\n'
