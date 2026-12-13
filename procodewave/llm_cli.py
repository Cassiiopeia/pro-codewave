"""설치된 에이전트 CLI(claude, codex)를 읽기 전용으로 실행"""
import subprocess
from pathlib import Path
from typing import Callable, List, Optional

from procodewave.core.trust import safe_which

CLI_ENGINES = ('claude-cli', 'codex-cli')
CLI_TIMEOUT_SECONDS = 900
_READ_ONLY_TOOLS = 'Read,Grep,Glob'


def build_command(engine: str, executable: str, model: str) -> List[str]:
    if engine == 'claude-cli':
        # safe-mode: 검사 대상 저장소의 훅·CLAUDE.md·플러그인 차단
        args = [executable, '-p', '--safe-mode', '--strict-mcp-config', '--no-session-persistence',
                '--tools', _READ_ONLY_TOOLS, '--allowedTools', _READ_ONLY_TOOLS, '--output-format', 'text']
    elif engine == 'codex-cli':
        # codex 는 도구 단위 제한이 없어 읽기 전용 sandbox 사용
        args = [executable, 'exec', '--sandbox', 'read-only', '--skip-git-repo-check', '--color', 'never']
    else:
        raise ValueError('unsupported engine: ' + engine)
    return args + (['--model', model] if model else [])


def _run(args: List[str], prompt: str, cwd: Optional[str]) -> str:
    done = subprocess.run(args, input=prompt, cwd=cwd, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=CLI_TIMEOUT_SECONDS)
    if done.returncode != 0:
        raise RuntimeError('CLI exit {}'.format(done.returncode))
    return done.stdout


def call_cli(engine: str, model: str, system: str, user: str, cwd: Optional[str],
             runner: Optional[Callable] = None) -> str:
    name = engine.split('-')[0]
    # which: Windows 의 .cmd 도 찾음
    executable = safe_which(name, Path(cwd) if cwd else None)
    if not executable:
        raise RuntimeError(name + ' CLI not found')
    # 긴 프롬프트는 인자 대신 stdin (Windows 명령줄 길이 제한)
    return (runner or _run)(build_command(engine, executable, model), system + '\n\n' + user, cwd)
