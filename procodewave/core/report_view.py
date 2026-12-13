"""Review result screens: Markdown for GitHub/files, text for terminals"""
import re
from pathlib import Path
from typing import Dict, List, Sequence
from urllib.parse import quote

from ..i18n import N_, t, tn
from .finding import SEVERITY_ORDER, Finding, severity_rank
from .languages import FENCE_LANGUAGES

SEVERITY_LABELS = {'critical': N_('Critical'), 'high': N_('High'), 'medium': N_('Medium'), 'low': N_('Low'),
                   'info': N_('Info')}
SEVERITY_ICONS = {'critical': '🔴', 'high': '🟠', 'medium': '🟡', 'low': '🔵', 'info': '⚪'}
_ANSI_COLORS = {'critical': '1;31', 'high': '31', 'medium': '33', 'low': '36', 'info': '90'}
CATEGORY_LABELS = {'defect': N_('Defect'), 'security': N_('Security'), 'sideeffect': N_('Side effect'),
                   'style': N_('Style')}
# code is expanded from this severity up
_OPEN_FROM = 'high'
# maximum locations with code shown per group
_MAX_SNIPPETS = 3


def _short_label(label: str) -> str:
    # 40-char commit SHA > 7 chars (the range label would fill a whole line)
    return re.sub(r'\b([0-9a-f]{7})[0-9a-f]{33}\b', r'\1', label)


def _text(text: str) -> str:
    return ' '.join(text.split()).replace('<', '&lt;')


def _group(findings: List[Finding]) -> List[List[Finding]]:
    """Same rule and message > one group, highest severity first"""
    groups: Dict[tuple, List[Finding]] = {}
    for f in findings:
        groups.setdefault((f.severity, f.rule_id, f.message), []).append(f)
    return sorted(groups.values(), key=lambda g: -severity_rank(g[0].severity))


def _severity_counts(findings: List[Finding]) -> str:
    counts = [(level, sum(1 for f in findings if f.severity == level)) for level in reversed(SEVERITY_ORDER)]
    return ' · '.join(f'{t(SEVERITY_LABELS[level])} {count}' for level, count in counts if count)


def headline(findings: List[Finding], is_incomplete: bool = False) -> str:
    """`is_incomplete`: an analyzer failed, so "no findings" must not read as "no problems"."""
    if not findings:
        return t('⚠️ Some checks could not run (0 findings)') if is_incomplete else t('✅ No findings')
    worst = max(findings, key=lambda f: severity_rank(f.severity)).severity
    verdict = t('Check before merging') if severity_rank(worst) >= severity_rank('high') else t('Review recommended')
    count = tn(len(findings), '{count} finding', '{count} findings')
    return f'{SEVERITY_ICONS.get(worst, "⚪")} {verdict}: {count}'


def _by_file(group: List[Finding]) -> Dict[str, List[Finding]]:
    files: Dict[str, List[Finding]] = {}
    for f in group:
        files.setdefault(f.file, []).append(f)
    return files


def _locations(group: List[Finding], link_base: str) -> List[str]:
    """One line per file: the name once + a link per line number (full path without links)"""
    out = []
    for path, found in _by_file(group).items():
        numbered = [f for f in found if f.line > 0]
        if not path:
            out.append(f"`{t('unknown location')}`")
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
    return tn(groups, ' ({count} kind)', ' ({count} kinds)') if groups < len(findings) else ''


def _item(number: int, group: List[Finding], link_base: str) -> List[str]:
    first = group[0]
    count = t(' · {count} places', count=len(group)) if len(group) > 1 else ''
    lines = [f'**{number}. {SEVERITY_ICONS.get(first.severity, "⚪")} {_text(first.message)}**{count}  ',
             '  \n'.join(_locations(group, link_base)), '']
    snippets = [f for f in group if f.evidence][:_MAX_SNIPPETS]
    if not snippets:
        return lines
    is_open = ' open' if severity_rank(first.severity) >= severity_rank(_OPEN_FROM) else ''
    category = t(CATEGORY_LABELS.get(first.category, first.category))
    lines += [f'<details{is_open}><summary>{t("Show code")} · {category} · <code>{first.rule_id}</code></summary>', '']
    for f in snippets:
        lines += ['```' + FENCE_LANGUAGES.get(Path(f.file).suffix.lower(), ''),
                  f.evidence.replace('```', "'''"), '```', '']
    return lines + ['</details>', '']


def _folded(title: str, body: List[str]) -> List[str]:
    return [f'<details><summary>{title}</summary>', ''] + body + ['', '</details>', '']


def _demote(markdown: str) -> str:
    return re.sub(r'(?m)^(#{1,4}) ', lambda m: '#' * (len(m.group(1)) + 2) + ' ', markdown)


def build_report_md(label: str, profile_name: str, files: List[str], findings: List[Finding],
                    notes: List[str], extras: Dict[str, str], link_base: str = '',
                    is_incomplete: bool = False) -> str:
    counts = f'{_severity_counts(findings)} · ' if findings else ''
    file_count = tn(len(files), '{count} file', '{count} files')
    out = [f'### {headline(findings, is_incomplete)}{_group_summary(findings)}', '',
           f'{counts}{file_count} · `{_short_label(label)}` · `{profile_name}`', '']
    for number, group in enumerate(_group(findings), 1):
        out += _item(number, group, link_base)
    if files:
        out += _folded(t('📁 Changed files: {count}', count=len(files)), [f'- `{name}`' for name in files])
    if notes:
        out += _folded(t('ℹ️ Skipped checks and notes: {count}', count=len(notes)), [f'- {note}' for note in notes])
    for name, markdown in extras.items():
        out += _folded(t('🔎 {name} impact analysis details', name=name), [_demote(markdown)])
    return '\n'.join(out).rstrip() + '\n'


def render_terminal(label: str, profile_name: str, files: List[str], findings: List[Finding],
                    notes: List[str], is_colored: bool = True, is_incomplete: bool = False) -> str:
    paint = (lambda code, text: f'\033[{code}m{text}\033[0m') if is_colored else (lambda code, text: text)
    summary = f'{_severity_counts(findings)} · ' if findings else ''
    file_count = tn(len(files), '{count} file', '{count} files')
    out = ['', paint('1', f'ProCodeWave  {headline(findings, is_incomplete)}{_group_summary(findings)}'),
           paint('90', f'{summary}{file_count} · {_short_label(label)} · {profile_name}'), '']
    # full path only when file names collide
    paths = {f.file for f in findings}
    names = [Path(p).name for p in paths]
    short = {p: Path(p).name if names.count(Path(p).name) == 1 else p for p in paths}
    for number, group in enumerate(_group(findings), 1):
        first = group[0]
        badge = paint(_ANSI_COLORS.get(first.severity, '0'), t(SEVERITY_LABELS.get(first.severity, first.severity)))
        count = t('  ({count} places)', count=len(group)) if len(group) > 1 else ''
        out.append(f'{number:>3}. {badge}  {paint("1", first.message.replace("`", ""))}{count}')
        for path, found in _by_file(group).items():
            numbers = ','.join(str(f.line) for f in found if f.line > 0)
            out.append(f'       {short[path] or t("unknown location")}:{numbers}'.rstrip(':'))
        if first.evidence:
            out.append(paint('2', '       │ ' + first.evidence.strip().splitlines()[0][:70]))
        out.append(paint('90', f'       {first.rule_id}'))
        out.append('')
    for note in notes:
        out.append(paint('90', f'  · {note}'))
    return '\n'.join(out).rstrip() + '\n'
