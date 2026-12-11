"""Thin presets: analyzer name -> `command` analyzer options. Users may override any key in `.pro-codewave.yml`."""
from __future__ import annotations

# 관리 설치본으로 실행할 때만 적용 (저장소 도구를 쓰면 저장소 방식 그대로)
MANAGED_OVERRIDES = {
    # 중간 이상 + 신뢰도 높음만, B704(markupsafe) 는 소음이 많아 제외
    'bandit': {'cmd': ['bandit', '-q', '-ll', '--confidence-level', 'high', '--skip', 'B704', '-f', 'sarif'],
               'severity': 'low'},
    # --isolated: 저장소 설정 무시, 결함 위주 규칙만, --no-cache: 저장소에 캐시를 만들지 않음
    'ruff': {'cmd': ['ruff', 'check', '--isolated', '--no-cache', '--select', 'E9,F',
                     '--output-format', 'sarif']},
    # 주입(G2xx)·TLS·키 길이 규칙만 (나머지는 라이브러리 코드에서 소음이 큼)
    'gosec': {'cmd': ['gosec', '-fmt', 'sarif', '-quiet', '-include=G201,G202,G203,G204,G402,G403', './...'],
              'severity': 'low'},
    # TypeScript 는 semgrep 규칙이 담당
    'eslint': {'exts': ['.js', '.jsx', '.mjs', '.cjs'], 'severity': 'low'},
}

# 검사 중에 저장소의 빌드 스크립트를 실행하는 도구
BUILD_SCRIPT_PRESETS = ('cargo-clippy',)
# fork PR 에서 추가하는 옵션: 코드 안의 제외 주석 무시
FORK_ARGUMENTS = {'gosec': ['-nosec'], 'bandit': ['--ignore-nosec'], 'ruff': ['--ignore-noqa']}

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
