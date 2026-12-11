"""Thin presets: analyzer name -> `command` analyzer options. Users may override any key in `.pro-codewave.yml`."""
from __future__ import annotations

# 관리 설치본으로 실행할 때만 적용 (저장소 도구를 쓰면 저장소 방식 그대로)
MANAGED_OVERRIDES = {
    # 중간 이상 + 신뢰도 높음만, B704(markupsafe) 는 소음이 많아 제외
    'bandit': {'cmd': ['bandit', '-q', '-ll', '--confidence-level', 'high', '--skip', 'B704', '-f', 'sarif'],
               'severity': 'low'},
    # TypeScript 는 semgrep 규칙이 담당
    'eslint': {'exts': ['.js', '.jsx', '.mjs', '.cjs'], 'severity': 'low'},
}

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
