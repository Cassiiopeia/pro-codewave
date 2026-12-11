"""`command` analyzer: run any CLI and parse sarif | json-lines | text-regex output into Findings."""
from __future__ import annotations

import json
import os
import re
import shlex
from typing import Any, Dict, List, Optional, Sequence

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import SEVERITY_ORDER, Finding
from procodewave.core.languages import LANGUAGES_DIR
from procodewave.tools import TOOLS, ensure_tool, tool_dir

from .base import (Analyzer, AnalyzerContext, AnalyzerSkipped, find_executable,
                   normalize_path, run_process)
from .presets import BUILD_SCRIPT_PRESETS, FORK_ARGUMENTS, MANAGED_OVERRIDES, PRESETS

_ESLINT_CONFIG = LANGUAGES_DIR / 'node' / 'eslint.config.mjs'
# 무엇을 실행할지 정하는 옵션
_EXECUTION_OPTIONS = ('cmd', 'format', 'regex', 'append_files')

_LEVEL_SEVERITY = {'error': 'high', 'warning': 'medium', 'note': 'low', 'none': 'info',
                   'critical': 'critical', 'high': 'high', 'medium': 'medium', 'low': 'low',
                   'info': 'info', 'informational': 'info', 'minor': 'low', 'major': 'medium',
                   'blocker': 'critical', 'fatal': 'critical', 'warn': 'medium', 'err': 'high'}


def _severity_from_score(score: float) -> str:
    if score >= 9.0:
        return 'critical'
    if score >= 7.0:
        return 'high'
    if score >= 4.0:
        return 'medium'
    return 'low' if score > 0 else 'info'


def map_severity(raw: Any, default: str = 'medium') -> str:
    s = str(raw or '').strip().lower()
    return _LEVEL_SEVERITY.get(s, s if s in SEVERITY_ORDER else default)


def parse_sarif(data: Dict[str, Any], repo_root, analyzer: str, *, severity: str = '',
                category: str = '') -> List[Finding]:
    out: List[Finding] = []
    for run in data.get('runs') or []:
        rules = {}
        for r in ((run.get('tool') or {}).get('driver') or {}).get('rules') or []:
            if r.get('id'):
                rules[r['id']] = r
        for res in run.get('results') or []:
            rule_id = res.get('ruleId') or (res.get('rule') or {}).get('id') or 'unknown'
            rule = rules.get(rule_id) or {}
            rprops = rule.get('properties') or {}
            props = res.get('properties') or {}
            level = res.get('level') or (rule.get('defaultConfiguration') or {}).get('level') or 'warning'
            sec_score = props.get('security-severity', rprops.get('security-severity'))
            sev = severity
            if not sev:
                try:
                    sev = _severity_from_score(float(sec_score))
                except (TypeError, ValueError):
                    sev = map_severity(level)
            cat = category
            if not cat:
                tags = [str(t).lower() for t in (rprops.get('tags') or [])]
                cat = 'security' if (sec_score is not None or 'security' in tags) else 'defect'
            msg = res.get('message') or {}
            text = msg.get('text') or msg.get('markdown') or rule.get('name') or rule_id
            locs = res.get('locations') or []
            phys = (locs[0].get('physicalLocation') if locs else None) or {}
            uri = (phys.get('artifactLocation') or {}).get('uri', '')
            region = phys.get('region') or {}
            out.append(Finding(
                rule_id=str(rule_id), severity=sev, category=cat,
                file=normalize_path(repo_root, uri) if uri else '',
                line=int(region.get('startLine') or 0), end_line=int(region.get('endLine') or 0),
                message=str(text).strip(), evidence=((region.get('snippet') or {}).get('text') or '').strip()[:300],
                analyzer=analyzer))
    return out


def parse_json_lines(text: str, repo_root, analyzer: str, *, severity: str = '',
                     category: str = '') -> List[Finding]:
    """One JSON object per line: file|path, line, message, rule|rule_id|code, severity|level, end_line."""
    out: List[Finding] = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw.startswith('{'):
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        f = o.get('file') or o.get('path') or o.get('filename') or ''
        out.append(Finding(
            rule_id=str(o.get('rule') or o.get('rule_id') or o.get('code') or analyzer),
            severity=severity or map_severity(o.get('severity') or o.get('level')),
            category=category or str(o.get('category') or 'defect'),
            file=normalize_path(repo_root, str(f)) if f else '',
            line=int(o.get('line') or o.get('start_line') or 0), end_line=int(o.get('end_line') or 0),
            message=str(o.get('message') or o.get('msg') or ''), evidence=str(o.get('evidence') or '')[:300],
            analyzer=analyzer))
    return out


def parse_text_regex(text: str, regex: str, repo_root, analyzer: str, *, severity: str = '',
                     category: str = '') -> List[Finding]:
    """regex named groups: file, line (required); message, rule, severity (optional)."""
    rx = re.compile(regex)
    out: List[Finding] = []
    for raw in text.splitlines():
        m = rx.search(raw.rstrip('\r'))
        if not m:
            continue
        g = m.groupdict()
        if not g.get('file') or not g.get('line'):
            continue
        out.append(Finding(
            rule_id=str(g.get('rule') or analyzer),
            severity=severity or map_severity(g.get('severity')), category=category or 'defect',
            file=normalize_path(repo_root, g['file']), line=int(g['line']),
            message=(g.get('message') or raw).strip(), evidence=raw.strip()[:300], analyzer=analyzer))
    return out


def _split_cmd(cmd: Any) -> List[str]:
    if isinstance(cmd, (list, tuple)):
        return [str(c) for c in cmd]
    posix = os.name != 'nt'
    parts = shlex.split(str(cmd), posix=posix)
    return parts if posix else [p[1:-1] if len(p) > 1 and p[0] == p[-1] and p[0] in '"\'' else p for p in parts]


def _tool_environment(name: str, is_repo_trusted: bool) -> Optional[Dict[str, str]]:
    if name != 'gosec':
        return None
    # 저장소의 cgo 설정으로 C 컴파일러를 실행하지 않음, fork PR 은 다른 Go 버전도 받지 않음
    environment = dict(os.environ, CGO_ENABLED='0')
    if not is_repo_trusted:
        environment['GOTOOLCHAIN'] = 'local'
    return environment


class CommandAnalyzer(Analyzer):
    def __init__(self, name: str = 'command', preset: Optional[Dict[str, Any]] = None):
        self.name = name
        self.preset = dict(preset or {})

    def _opts(self, options: Dict[str, Any]) -> Dict[str, Any]:
        return {**self.preset, **(options or {})}

    def _files(self, opts: Dict[str, Any], files: Sequence[str]) -> List[str]:
        exts = tuple(str(e).lower() for e in (opts.get('exts') or []))
        return [f for f in files if not exts or f.lower().endswith(exts)]

    def applies(self, profile: Any, changed_files: Sequence[str]) -> bool:
        # preset analyzers filter by extension; user `command` entries decide at run time
        return bool(self._files(self.preset, changed_files))

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        is_preset = self.name in PRESETS
        if not is_preset and not ctx.is_repo_trusted:
            raise AnalyzerSkipped(f'{self.name}: fork PR 에서는 저장소 설정의 명령을 실행하지 않음')
        options = dict(ctx.options or {})
        if not ctx.is_repo_trusted:
            # fork PR: 빌드 스크립트를 실행하는 도구는 끄고, 저장소가 바꾼 실행 설정은 무시
            if self.name in BUILD_SCRIPT_PRESETS:
                raise AnalyzerSkipped(f'{self.name}: fork PR 에서는 빌드를 실행하는 도구를 쓰지 않음')
            options = {key: value for key, value in options.items() if key not in _EXECUTION_OPTIONS}
        # 관리 설치본 사용 여부 (use_local_tools 면 PATH·node_modules)
        is_managed = is_preset and self.name in TOOLS and not ctx.is_local_tool_allowed
        managed = MANAGED_OVERRIDES.get(self.name, {}) if is_managed else {}
        opts = {**self.preset, **managed, **options}
        # 내장 eslint 설정을 쓰는 동안 저장소의 명령은 받지 않음
        if is_managed and self.name == 'eslint':
            opts['cmd'] = self.preset['cmd']
            opts['format'] = self.preset['format']
        cmd = opts.get('cmd')
        if not cmd:
            raise AnalyzerSkipped(f'{self.name}: `cmd` 가 지정되지 않음')
        files = self._files(opts, ctx.changed_files)
        if not files:
            return []
        args = _split_cmd(cmd)
        if is_managed and args[0] == self.name:
            args = self._managed_args(args)
        else:
            exe = find_executable(args[0], ctx.repo_root, ctx.is_local_tool_allowed)
            if not exe:
                raise AnalyzerSkipped(f'{self.name}: 실행 파일 `{args[0]}` 없음 — 건너뜀')
            args[0] = exe
        if '{files}' in args:
            i = args.index('{files}')
            args[i:i + 1] = files
        elif opts.get('append_files', True):
            args += files
        fmt = str(opts.get('format') or 'sarif').lower()
        if not ctx.is_repo_trusted and is_preset:
            # fork PR: 코드 안의 제외 주석을 인정하지 않음 (옵션은 검사 대상 앞에)
            args[1 + (self.name == 'ruff'):1 + (self.name == 'ruff')] = FORK_ARGUMENTS.get(self.name, [])
        environment = _tool_environment(self.name, ctx.is_repo_trusted)
        proc = run_process(args, ctx.repo_root, int(opts.get('timeout') or 300), environment)
        out = proc.stdout or ''
        if fmt == 'text-regex':
            out = out + '\n' + (proc.stderr or '')
        kw = {'severity': str(opts.get('severity') or ''), 'category': str(opts.get('category') or '')}
        if fmt == 'sarif':
            try:
                found = parse_sarif(json.loads(out), ctx.repo_root, self.name, **kw)
            except ValueError:
                if proc.returncode not in (0, 1) or out.strip():
                    raise RuntimeError(f'{self.name}: SARIF 출력을 해석할 수 없음 (rc={proc.returncode}) {(proc.stderr or out)[-200:].strip()}')
                found = []
        elif fmt == 'json-lines':
            found = parse_json_lines(out, ctx.repo_root, self.name, **kw)
        elif fmt == 'text-regex':
            if not opts.get('regex'):
                raise AnalyzerSkipped(f'{self.name}: text-regex 형식에는 `regex` 가 필요함')
            found = parse_text_regex(out, str(opts['regex']), ctx.repo_root, self.name, **kw)
        else:
            raise AnalyzerSkipped(f'{self.name}: 알 수 없는 format `{fmt}`')
        keep = set(ctx.changed_files)
        found = [f for f in found if not f.file or f.file in keep]
        if not is_preset:
            return found
        # 내장 도구: 추가된 줄의 결과만, 구문 분석 실패(rule 없음)는 제외
        added = {item.path: {number for number, _ in item.added} for item in parse_diff(ctx.diff_text)}
        return [f for f in found if f.rule_id != 'unknown' and (not f.line or f.line in added.get(f.file, ()))]

    def _managed_args(self, args: List[str]) -> List[str]:
        executable, reason = ensure_tool(self.name)
        if not executable:
            raise AnalyzerSkipped(f'{reason} — 건너뜀')
        args = [str(executable)] + args[1:]
        if self.name != 'eslint':
            return args
        # 설정·포매터는 설치 폴더 기준 (저장소 안의 파일은 읽지 않음)
        folder = tool_dir(TOOLS['eslint'])
        config = folder / 'eslint.config.mjs'
        content = _ESLINT_CONFIG.read_text(encoding='utf-8')
        # 동시 실행이 잘린 파일을 읽지 않게 교체 방식으로 기록
        if not config.is_file() or config.read_text(encoding='utf-8') != content:
            temporary = folder / f'eslint.config.{os.getpid()}.tmp'
            temporary.write_text(content, encoding='utf-8')
            os.replace(str(temporary), str(config))
        formatter = folder / 'node_modules' / '@microsoft' / 'eslint-formatter-sarif' / 'sarif.js'
        # args[3:] = 내장 명령 뒤에 붙은 검사 대상 파일
        return [args[0], '--no-config-lookup', '--no-inline-config', '-c', str(config),
                '--format', str(formatter)] + args[3:]
