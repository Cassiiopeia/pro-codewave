"""`command` analyzer: run any CLI and parse sarif | json-lines | text-regex output into Findings."""
from __future__ import annotations

import json
import os
import re
import shlex
from typing import Any, Dict, List, Optional, Sequence

from procodewave.core.finding import SEVERITY_ORDER, Finding
from procodewave.core.trust import TRUST_FLAG
from procodewave.i18n import t

from .base import (Analyzer, AnalyzerContext, AnalyzerSkipped, as_path_argument, find_executable,
                   normalize_path, run_process)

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


def _sarif_unscanned_files(data: Dict[str, Any]) -> List[str]:
    """Files the tool reports it failed on (bandit: exit code 0 and no findings for them)"""
    uris = []
    for run in data.get('runs') or []:
        for invocation in run.get('invocations') or []:
            notices = (invocation.get('toolConfigurationNotifications') or []) + \
                (invocation.get('toolExecutionNotifications') or [])
            for notice in notices:
                if notice.get('level') == 'error':
                    for location in notice.get('locations') or []:
                        uri = ((location.get('physicalLocation') or {}).get('artifactLocation') or {}).get('uri')
                        if uri:
                            uris.append(uri)
    return list(dict.fromkeys(uris))


def parse_json_lines(text: str, repo_root, analyzer: str, *, severity: str = '',
                     category: str = '') -> List[Finding]:
    """One JSON object per line: file|path, line, message, rule|rule_id|code, severity|level, end_line."""
    out: List[Finding] = []
    # only '\n' ends a record: U+2028 and U+2029 may stand inside a JSON string
    for raw in text.split('\n'):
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

    def _preset_args(self, ctx: AnalyzerContext, executable: str, timeout: int) -> List[str]:
        """Options the preset adds to its own command: extra settings + the rules this version knows"""
        extra_args = self.preset.get('extra_args')
        args = list(extra_args(ctx.repo_root)) if extra_args else []
        rules = list(self.preset.get('rules') or [])
        if not rules:
            return args
        listing = run_process([executable, *self.preset['rule_list_args']], ctx.repo_root, timeout)
        known = self.preset['known_rules'](listing.stdout or '')
        # an unreadable list: pass everything and let the tool report what is wrong
        selected = [r for r in rules if r in known] if known else rules
        missing = [r for r in rules if r not in selected]
        if missing:
            ctx.notes.append(t('{name}: rules unknown to the installed version were not run: {rules}',
                               name=self.name, rules=', '.join(missing)))
        if not selected:
            raise AnalyzerSkipped(t('{name}: the installed version knows none of the rules; skipped', name=self.name))
        return args + [self.preset['rules_flag'], ','.join(selected)]

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        opts = self._opts(ctx.options)
        cmd = opts.get('cmd')
        if not cmd:
            raise AnalyzerSkipped(t('{name}: `cmd` is not set', name=self.name))
        files = self._files(opts, ctx.changed_files)
        is_own_command = 'cmd' in ctx.options
        # the preset's skipped files belong to the preset's command; a user's own `cmd` gets every file
        skip = ctx.options.get('skip_files') or ('' if is_own_command else opts.get('skip_files'))
        if skip:
            files = [f for f in files if not re.search(str(skip), f)]
        if not files:
            return []
        args = _split_cmd(cmd)
        # presets that run repository code (eslint.config.js, build.rs), unless the user set `cmd` themselves
        is_blocked = bool(self.preset.get('runs_repo_code')) and not ctx.is_trusted and not is_own_command
        exe = find_executable(args[0], ctx.repo_root, ctx.is_trusted)
        if not exe:
            raise AnalyzerSkipped(t('{name}: executable `{command}` not found; skipped', name=self.name, command=args[0]))
        if is_blocked:
            raise AnalyzerSkipped(t('{name}: skipped because this tool runs code from the repository '
                                    '(use {flag} if you trust it)', name=self.name, flag=TRUST_FLAG))
        args[0] = exe
        if not is_own_command:
            args += self._preset_args(ctx, exe, int(opts.get('timeout') or 300))
        files = [as_path_argument(f) for f in files]
        if '{files}' in args:
            i = args.index('{files}')
            args[i:i + 1] = files
        elif opts.get('append_files', True):
            args += files
        fmt = str(opts.get('format') or 'sarif').lower()
        proc = run_process(args, ctx.repo_root, int(opts.get('timeout') or 300),
                           None if ctx.is_trusted else self.preset.get('untrusted_env'))
        out = proc.stdout or ''
        if fmt == 'text-regex':
            out = out + '\n' + (proc.stderr or '')
        kw = {'severity': str(opts.get('severity') or ''), 'category': str(opts.get('category') or '')}
        if fmt == 'sarif':
            try:
                data = json.loads(out)
                found = parse_sarif(data, ctx.repo_root, self.name, **kw)
                unscanned = _sarif_unscanned_files(data)
                if unscanned:
                    ctx.notes.append(t('{name}: could not scan: {files}', name=self.name,
                                       files=', '.join(normalize_path(ctx.repo_root, u) for u in unscanned)))
            except ValueError:
                if proc.returncode not in (0, 1) or out.strip():
                    raise RuntimeError(t('{name}: cannot parse the SARIF output (rc={code}) {detail}', name=self.name,
                                       code=proc.returncode, detail=(proc.stderr or out)[-200:].strip()))
                found = []
        elif fmt == 'json-lines':
            found = parse_json_lines(out, ctx.repo_root, self.name, **kw)
        elif fmt == 'text-regex':
            if not opts.get('regex'):
                raise AnalyzerSkipped(t('{name}: the text-regex format needs `regex`', name=self.name))
            found = parse_text_regex(out, str(opts['regex']), ctx.repo_root, self.name, **kw)
        else:
            raise AnalyzerSkipped(t('{name}: unknown format `{format}`', name=self.name, format=fmt))
        adjust_finding = self.preset.get('adjust_finding')
        if adjust_finding and not is_own_command and 'severity' not in ctx.options:
            for finding in found:
                adjust_finding(finding)
        keep = set(ctx.changed_files)
        return [f for f in found if not f.file or f.file in keep]
