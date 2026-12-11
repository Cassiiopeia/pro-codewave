"""Thin presets: analyzer name -> `command` analyzer options. Users may override any key in `.pro-codewave.yml`."""
from __future__ import annotations

PRESETS = {
    'ruff': {
        'cmd': ['ruff', 'check', '--output-format', 'sarif'], 'format': 'sarif',
        'exts': ['.py'], 'category': 'style', 'severity': 'low',
    },
    'bandit': {
        'cmd': ['bandit', '-q', '-f', 'sarif'], 'format': 'sarif',
        'exts': ['.py'], 'category': 'security',
    },
    'eslint': {
        'cmd': ['eslint', '--format', '@microsoft/eslint-formatter-sarif'], 'format': 'sarif',
        'exts': ['.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx'], 'category': 'defect',
    },
    'gosec': {
        'cmd': ['gosec', '-fmt', 'sarif', '-quiet', './...'], 'format': 'sarif',
        'exts': ['.go'], 'append_files': False, 'category': 'security',
    },
    'cargo-clippy': {
        'cmd': ['cargo', 'clippy', '--quiet', '--message-format', 'short'], 'format': 'text-regex',
        'exts': ['.rs'], 'append_files': False, 'category': 'defect',
        'regex': r'^(?P<file>.+?):(?P<line>\d+):\d+: (?P<severity>warning|error)(?:\[(?P<rule>[^\]]+)\])?: (?P<message>.*)$',
        'timeout': 900,
    },
}
