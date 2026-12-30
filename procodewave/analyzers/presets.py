"""Thin presets: analyzer name -> `command` analyzer options. Users may override any key in `.pro-codewave.yml`."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, List, Set

from procodewave.core import trust

# Default Python rules: only those that name a failure or a concrete risk. Style belongs to the project's own lint.
# A rule that fired on the tuning half of bench/ and was never judged correct is left out.
# Syntax errors are reported by ruff whatever is selected.
_RUFF_RULES = {
    'F821': 'undefined name: NameError',
    'F822': 'undefined name in __all__: star import fails',
    'F823': 'local used before assignment: UnboundLocalError',
    'F631': 'assert on a tuple: always passes',
    'F632': '`is` with a literal: comparison depends on object identity',
    'F633': 'print >> stream: TypeError',
    'F634': 'if on a tuple: always true',
    'F701': 'break outside a loop: does not compile',
    'F702': 'continue outside a loop: does not compile',
    'F704': 'yield outside a function: does not compile',
    'F706': 'return outside a function: does not compile',
    'F707': 'bare except not last: does not compile',
    'F501': 'broken % format string: ValueError',
    'F502': '% format needs a mapping: TypeError',
    'F503': '% format needs a sequence: TypeError',
    'F505': '% format name missing: KeyError',
    'F506': '% format mixes positional and named: ValueError',
    'F507': '% format argument count wrong: TypeError',
    'F508': '% * needs a sequence: TypeError',
    'F509': 'unsupported % format character: ValueError',
    'F521': 'broken .format string: ValueError',
    'F524': '.format argument missing: KeyError or IndexError',
    'F525': '.format mixes automatic and manual numbering: ValueError',
    'F601': 'repeated dict key: the earlier value is lost',
    'F602': 'repeated dict key variable: the earlier value is lost',
    'B002': '++n does nothing: the counter does not change',
    'B012': 'return or break in finally: the exception is swallowed',
    'B015': 'comparison result unused: a missing assert or assignment',
    'B016': 'raise of a literal: TypeError',
    'B020': 'loop variable overrides the iterable',
    'B023': 'closure over a loop variable: sees the last value',
    'B025': 'same exception caught twice: the second handler never runs',
    'B029': 'except (): catches nothing',
    'B030': 'except on a non-exception: TypeError while handling',
    'B031': 'groupby group used twice: empty the second time',
    'B032': '`x: y` where `x = y` was meant: nothing is assigned',
    'B035': 'constant key in a dict comprehension: one entry survives',
    'RUF006': 'asyncio task not kept: may be garbage collected mid-run',
    'PLE0100': 'yield in __init__: TypeError',
    'PLE0101': 'value returned from __init__: TypeError',
    'PLE0115': 'name both nonlocal and global: does not compile',
    'PLE0117': 'nonlocal without an outer binding: does not compile',
    'PLE0118': 'name used before its global statement: does not compile',
    'PLE0237': 'attribute missing from __slots__: AttributeError',
    'PLE0302': 'special method with the wrong parameters: TypeError',
    'PLE0303': '__len__ returns a non-integer: TypeError',
    'PLE0305': '__index__ returns a non-integer: TypeError',
    'PLE0307': '__str__ returns a non-string: TypeError',
    'PLE0604': 'non-string in __all__: TypeError on star import',
    'PLE0605': 'invalid __all__ value: star import misbehaves',
    'PLE0643': 'constant index out of range: IndexError',
    'PLE1132': 'keyword argument repeated: TypeError',
    'PLE1142': 'await outside async: does not compile',
    'PLE1205': 'too many logging arguments: the message is lost',
    'PLE1206': 'too few logging arguments: the message is lost',
    'PLE1300': 'bad format character: ValueError',
    'PLE1307': 'format type does not match the value: TypeError',
    'PLE1310': 'strip() with repeated characters: not the substring the code means',
    'PLE1507': 'os.getenv with a non-string key: TypeError',
    'PLE1700': 'yield from in async def: does not compile',
    'PLR1708': 'raise StopIteration in a generator: RuntimeError',
}

_BANDIT_RULES = {
    'B102': 'exec: runs text as code',
    'B103': 'chmod opens a file to everyone',
    'B201': 'Flask debug mode: remote code execution',
    'B202': 'tar/zip extraction without checks: writes outside the folder',
    'B304': 'broken cipher',
    'B306': 'mktemp: another process can take the file first',
    'B307': 'eval: runs text as code',
    'B323': 'TLS context without certificate checks',
    'B501': 'TLS certificate check turned off',
    'B502': 'broken SSL/TLS version',
    'B505': 'key too short',
    'B506': 'yaml.load: builds arbitrary objects',
    'B507': 'SSH host key not checked',
    'B602': 'subprocess with shell=True: command injection',
    'B604': 'call with shell=True: command injection',
    'B605': 'command run through the shell: command injection',
    'B608': 'SQL built from strings: SQL injection',
    'B609': 'wildcard in a command: file names become options',
    'B610': 'Django extra(): SQL injection',
    'B611': 'Django RawSQL: SQL injection',
    'B612': 'logging config listener: runs received code',
    'B613': 'bidirectional control characters: code reads differently than it runs',
    'B701': 'Jinja2 without autoescape: XSS',
    'B703': 'Django mark_safe on a variable: XSS',
    'B704': 'Markup on a variable: XSS',
}

# test code, where asserts, fixed passwords and shell calls are normal
_TEST_FILES = r'(^|/)(tests?|testing)/|(^|/)(test_[^/]*|conftest|[^/]*_test)\.py$'

# ruff severity: cannot compile = high, raises when the line runs = medium, the rest (silent slips) = low
_RUFF_HIGH = {'invalid-syntax', 'F701', 'F702', 'F704', 'F706', 'F707', 'PLE0115', 'PLE0117', 'PLE0118', 'PLE1142',
              'PLE1700'}
_RUFF_MEDIUM = {'F821', 'F822', 'F823', 'F633', 'F501', 'F502', 'F503', 'F505', 'F506', 'F507', 'F508', 'F509', 'F521',
                'F524', 'F525', 'B016', 'B030', 'PLE0100', 'PLE0101', 'PLE0237', 'PLE0302', 'PLE0303', 'PLE0305',
                'PLE0307', 'PLE0604', 'PLE0643', 'PLE1132', 'PLE1300', 'PLE1307', 'PLE1507', 'PLR1708'}


def _adjust_ruff_finding(finding: Any) -> None:
    # ruff before 0.10 gives a syntax error no rule id
    if finding.rule_id == 'unknown':
        finding.rule_id = 'invalid-syntax'
    # test code stays low: shown, but it does not block a merge
    if not re.search(_TEST_FILES, finding.file):
        if finding.rule_id in _RUFF_HIGH:
            finding.severity = 'high'
        elif finding.rule_id in _RUFF_MEDIUM:
            finding.severity = 'medium'


def _ruff_project_builtins(repo_root: Path) -> List[str]:
    """`builtins` of the reviewed project's ruff settings: the only setting read, and only plain names"""
    try:
        import tomllib
    except ImportError:  # Python 3.9 and 3.10
        return []
    for name in ('.ruff.toml', 'ruff.toml', 'pyproject.toml'):
        path = Path(repo_root) / name
        if not path.is_file() or trust.is_outside_repository(path, Path(repo_root)):
            continue
        try:
            data = tomllib.loads(path.read_text(encoding='utf-8'))
            if name == 'pyproject.toml':
                data = data['tool']['ruff']
        except (OSError, ValueError, KeyError, TypeError):
            continue
        names = data.get('builtins')
        if isinstance(names, list) and all(isinstance(n, str) and n.isidentifier() for n in names):
            return names
        return []
    return []


def _ruff_extra_args(repo_root: Path) -> List[str]:
    # `_` is installed as a builtin by gettext
    names = dict.fromkeys(['_', *_ruff_project_builtins(repo_root)])
    return ['--config', 'builtins=[{}]'.format(', '.join("'{}'".format(n) for n in names))]


def _ruff_known_rules(listing: str) -> Set[str]:
    try:
        return {rule['code'] for rule in json.loads(listing) if not rule.get('preview')}
    except (ValueError, KeyError, TypeError):
        return set()


def _bandit_known_rules(listing: str) -> Set[str]:
    _, _, loaded = listing.partition('tests were discovered and loaded')
    return set(re.findall(r'^\s+(B\d{3})\b', loaded, re.MULTILINE))


# `rules` are passed after `rules_flag`, leaving out those the installed version does not list
PRESETS = {
    'ruff': {
        # --isolated: the reviewed project's lint settings do not decide what a review reports
        'cmd': ['ruff', 'check', '--isolated', '--no-cache', '--output-format', 'sarif'], 'format': 'sarif',
        'exts': ['.py'], 'category': 'defect', 'severity': 'low',
        'rules': _RUFF_RULES, 'rules_flag': '--select', 'extra_args': _ruff_extra_args,
        'rule_list_args': ['rule', '--all', '--output-format', 'json'], 'known_rules': _ruff_known_rules,
        'adjust_finding': _adjust_ruff_finding,
    },
    'bandit': {
        'cmd': ['bandit', '-q', '-f', 'sarif'], 'format': 'sarif',
        'exts': ['.py'], 'category': 'security', 'skip_files': _TEST_FILES,
        'rules': _BANDIT_RULES, 'rules_flag': '-t', 'rule_list_args': ['--help'], 'known_rules': _bandit_known_rules,
    },
    'eslint': {
        'cmd': ['eslint', '--format', '@microsoft/eslint-formatter-sarif'], 'format': 'sarif',
        'exts': ['.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx'], 'category': 'defect',
        'runs_repo_code': True,
    },
    'gosec': {
        'cmd': ['gosec', '-fmt', 'sarif', '-quiet', './...'], 'format': 'sarif',
        'exts': ['.go'], 'append_files': False, 'category': 'security',
        # cgo runs compiler options chosen by the repository
        'untrusted_env': {'CGO_ENABLED': '0'},
    },
    'cargo-clippy': {
        'cmd': ['cargo', 'clippy', '--quiet', '--message-format', 'short'], 'format': 'text-regex',
        'exts': ['.rs'], 'append_files': False, 'category': 'defect',
        'regex': r'^(?P<file>.+?):(?P<line>\d+):\d+: (?P<severity>warning|error)(?:\[(?P<rule>[^\]]+)\])?: (?P<message>.*)$',
        'timeout': 900, 'runs_repo_code': True,
    },
}
