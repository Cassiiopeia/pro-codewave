"""One place that hides secret values, whatever tool reported them.

Applied to everything that leaves the process: findings (message and code), reports, notes,
JSON, and what is sent to an LLM. Two layers: patterns that recognise a secret in any text,
and the values learned from the reviewed code, so a tool that quotes a value in its own
words is covered too.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List, Set

from procodewave.secret_files import is_secret_path

# real token formats: always a secret, wherever it appears
_TOKENS = re.compile(
    r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{30,}|'
    r'\bxox[baprs]-[A-Za-z0-9-]{10,}|\bglpat-[A-Za-z0-9_-]{20,}|\bAIza[0-9A-Za-z_-]{35}|'
    r'\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}|\bnpm_[A-Za-z0-9]{36}|\bsk-[A-Za-z0-9_-]{20,}|'
    r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}')
# the header and the lines that look like key material after it (also in a diff, or joined with \\n);
# never "everything up to the end", so a quoted header alone does not swallow a report
_KEY_BLOCK = re.compile(
    r'(-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----)'
    r'((?:(?:\\[rn]|[ \t\r]*\n[+\- ]?)[ \t]*(?:(?:Proc-Type|DEK-Info|Version|Comment):[^\n]*|[A-Za-z0-9+/=]{8,}|(?=\n|\\[rn])))+)')
_KEY_BODY_LINE = re.compile(r'[A-Za-z0-9+/=]{16,}')

_NAMES = (r'(?:passw(?:or)?d|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|'
          r'client[_-]?secret|credential|auth[_-]?key|비밀번호|암호)')
_QUOTED = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\\n])*`'
# password = "x" · "password": "x" · setPassword("x") · put("password", "x")
_ASSIGNED = re.compile(
    r'(?i)' + _NAMES + r'[A-Za-z0-9_.-]{0,40}["\']?\]?\s*(?::\s*[A-Za-z_][\w\[\]]{0,20}\s*)?'
    r'(?:==|!=|:=|=>|[:=,(])\s*[rbfu]{0,2}(' + _QUOTED + r')')
# KEY=value in env, properties, ini and yaml files
_CONFIG_VALUE = re.compile(
    r'(?im)^[+\- ]?\s*(?:export\s+)?[\w.-]{0,60}?' + _NAMES + r'[\w.-]{0,40}\s*[=:]\s*'
    r'([^\s\'"`,;()\[\]{}<$][^\s\'"`,;()\[\]{}<]{3,})\s*$')
_XML_VALUE = re.compile(r'(?i)<[\w:.-]{0,40}' + _NAMES + r'[\w:.-]{0,40}>([^<\n]{3,})</')
_URL_PASSWORD = re.compile(r'[a-zA-Z][a-zA-Z0-9+.-]{1,20}://[^\s:/@\'"]{0,80}:([^\s/@\'"]{3,})@')
_AUTH_HEADER = re.compile(r'(?i)\b(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{16,})')
# messages of other tools quote the value: Possible hardcoded password: 'x'
_TOOL_QUOTE = re.compile(r'(?i)hardcoded[ _-]?(?:password|secret|token|key)[^\'"\n:]{0,40}:\s*([\'"].*[\'"])')
_SECRET_RULE = re.compile(r'(?i)secret|passw|credential|token|api[_-]?key|private[_-]?key|\bB10[5-7]\b|\bS10[5-7]\b')
_LITERAL = re.compile(_QUOTED)
_PLACEHOLDER = re.compile(
    r'(?i)^(?:\$\{.*\}|\$\(.*\)|\$\w+|<.*>|\{.*\}|%.*%|\*{3,}|x{3,}|\.{3,}|.{0,4}\*\*\*|password|passwd|secret|token|'
    r'changeme|change[_-]?me|your[_-].*|example.*|dummy.*|placeholder.*|none|null|true|false|env\..*|'
    r'process\.env.*|os\.environ.*)$')
# shorter values are only hidden where they stand, not replaced all over the report
_MINIMUM_GLOBAL_LENGTH = 6


def mask(value: str) -> str:
    """Same shape as the generic rules: a long value keeps four characters as a hint"""
    return value[:4] + '***' if len(value) > 8 else '***'


def _unquote(literal: str) -> str:
    return literal[1:-1] if len(literal) > 1 and literal[0] == literal[-1] and literal[0] in '"\'`' else literal


def _is_worth_hiding(value: str) -> bool:
    return len(value) >= 3 and not _PLACEHOLDER.match(value)


def _is_config_secret(value: str) -> bool:
    # an unquoted value that is a plain identifier or attribute access is code, not a secret
    return _is_worth_hiding(value) and not re.fullmatch(r'[A-Za-z_]+(?:\.[A-Za-z_]+)*', value)


def _is_distinct(value: str) -> bool:
    """Safe to replace everywhere: an ordinary word such as "default" would wreck the report and the review"""
    return len(value) >= _MINIMUM_GLOBAL_LENGTH and not _PLACEHOLDER.match(value) \
        and (len(value) >= 16 or bool(re.search(r'[0-9]|[^A-Za-z_./ -]', value)))


def secret_values(text: str) -> Set[str]:
    """Every value in `text` that looks like a secret"""
    found: Set[str] = set(_TOKENS.findall(text))
    for pattern in (_ASSIGNED, _URL_PASSWORD, _AUTH_HEADER, _XML_VALUE):
        found.update(v for v in (_unquote(m) for m in pattern.findall(text)) if _is_worth_hiding(v))
    found.update(v for v in _CONFIG_VALUE.findall(text) if _is_config_secret(v))
    for _, body in _KEY_BLOCK.findall(text):
        found.update(_KEY_BODY_LINE.findall(body))
    return found


def _mask_group(match: 're.Match[str]', group: int = 1) -> str:
    raw = match.group(group)
    value = _unquote(raw)
    check = _is_config_secret if match.re is _CONFIG_VALUE else _is_worth_hiding
    if not check(value):
        return match.group(0)
    shown = mask(value)
    if value != raw:
        shown = raw[0] + shown + raw[-1]
    start, end = match.start(group) - match.start(0), match.end(group) - match.start(0)
    return match.group(0)[:start] + shown + match.group(0)[end:]


def mask_patterns(text: str) -> str:
    """Pattern layer only: safe for any text, also without knowing the reviewed code"""
    if not text:
        return text
    text = _KEY_BLOCK.sub(lambda m: m.group(1) + _KEY_BODY_LINE.sub('***', m.group(2)), text)
    text = _TOKENS.sub(lambda m: mask(m.group(0)), text)
    text = _TOOL_QUOTE.sub(lambda m: m.group(0)[:m.start(1) - m.start(0)] + "'***'", text)
    for pattern in (_ASSIGNED, _URL_PASSWORD, _AUTH_HEADER, _XML_VALUE, _CONFIG_VALUE):
        text = pattern.sub(_mask_group, text)
    return text


class Redactor:
    """Learns the secrets of the reviewed code, then hides them in everything that goes out"""

    def __init__(self, texts: Iterable[str] = ()):
        self._values: Set[str] = set()
        self._ordered: List[str] = []
        for text in texts:
            self.learn(text)

    def learn(self, text: str) -> None:
        self._add(secret_values(text or ''))

    def _add(self, values: Iterable[str]) -> None:
        fresh = {v for v in values if _is_distinct(v)} - self._values
        if fresh:
            self._values |= fresh
            self._ordered = sorted(self._values, key=len, reverse=True)

    def clean(self, text: str) -> str:
        if not text:
            return text
        for value in self._ordered:
            if value in text:
                text = text.replace(value, mask(value))
        return mask_patterns(text)

    def clean_any(self, data: Any) -> Any:
        """Strings inside dicts and lists (JSON output, commit metadata)"""
        if isinstance(data, str):
            return self.clean(data)
        if isinstance(data, list):
            return [self.clean_any(item) for item in data]
        if isinstance(data, tuple):
            return tuple(self.clean_any(item) for item in data)
        if isinstance(data, dict):
            return {key: self.clean_any(value) for key, value in data.items()}
        return data

    def clean_findings(self, findings: list) -> list:
        """A line one tool calls a secret stays hidden when another tool quotes the same line"""
        secret_lines = set()
        for finding in findings:
            if _SECRET_RULE.search(finding.rule_id) or _SECRET_RULE.search(finding.message):
                secret_lines.add((finding.file, finding.line))
        for finding in findings:
            if (finding.file, finding.line) in secret_lines:
                self._add(_unquote(v) for v in _LITERAL.findall(finding.evidence))
        for finding in findings:
            is_secret_line = (finding.file, finding.line) in secret_lines
            evidence = self.clean(finding.evidence)
            if is_secret_path(finding.file) and evidence:
                evidence = '***'
            elif is_secret_line:
                evidence = _LITERAL.sub(
                    lambda m: m.group(0) if not _is_worth_hiding(_unquote(m.group(0))) or '***' in m.group(0)
                    else m.group(0)[0] + mask(_unquote(m.group(0))) + m.group(0)[-1], evidence)
            finding.evidence = evidence
            finding.message = self.clean(finding.message)
        return findings
