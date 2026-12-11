"""외부 분석 도구: 고정 버전을 홈 폴더 안에만 설치 (프로젝트·전역 환경은 건드리지 않음)"""
import contextlib
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

# CLI·Action 이 켜는 자동 설치 스위치 (라이브러리·테스트 호출은 설치하지 않음)
AUTO_INSTALL_ENV = 'PROCODEWAVE_AUTO_INSTALL'
_MINIMUM_TOOL_PYTHON = (3, 10)
_INSTALL_TIMEOUT_SECONDS = 600
# 이보다 오래된 잠금은 죽은 프로세스의 것
_STALE_LOCK_SECONDS = 900


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    kind: str  # python | node
    packages: Tuple[str, ...]


TOOLS = {spec.name: spec for spec in (
    ToolSpec('semgrep', '1.189.0', 'python', ('semgrep==1.189.0',)),
    ToolSpec('ruff', '0.17.7', 'python', ('ruff==0.17.7',)),
    ToolSpec('bandit', '1.9.4', 'python', ('bandit[sarif]==1.9.4',)),
    ToolSpec('eslint', '10.16.0', 'node', ('eslint@10.16.0', 'eslint-plugin-security@4.2.1',
                                           '@microsoft/eslint-formatter-sarif@3.1.0')),
)}


def tools_home() -> Path:
    return Path(os.environ.get('PROCODEWAVE_HOME') or Path.home() / '.pro-codewave') / 'tools'


def tool_dir(spec: ToolSpec) -> Path:
    return tools_home() / f'{spec.name}-{spec.version}'


def executable_path(spec: ToolSpec, folder: Path) -> Path:
    is_windows = os.name == 'nt'
    if spec.kind == 'node':
        return folder / 'node_modules' / '.bin' / (spec.name + ('.cmd' if is_windows else ''))
    return folder / 'venv' / ('Scripts' if is_windows else 'bin') / (spec.name + ('.exe' if is_windows else ''))


def is_installed(spec: ToolSpec) -> bool:
    folder = tool_dir(spec)
    return (folder / '.ok').is_file() and executable_path(spec, folder).exists()


def find_tool_python() -> Optional[str]:
    """도구 venv 를 만들 3.10 이상 파이썬"""
    if sys.version_info >= _MINIMUM_TOOL_PYTHON:
        return sys.executable
    check = f'import sys; sys.exit(sys.version_info < {_MINIMUM_TOOL_PYTHON})'
    for name in ('python3.13', 'python3.12', 'python3.11', 'python3.10', 'python3', 'python'):
        found = shutil.which(name)
        if found and subprocess.run([found, '-c', check], capture_output=True).returncode == 0:
            return found
    return None


def _install_commands(spec: ToolSpec, folder: Path) -> Tuple[list, str]:
    """(실행할 명령들, 못 하는 이유)"""
    if spec.kind == 'node':
        npm = shutil.which('npm')
        if not npm:
            return [], 'Node(npm) 가 필요합니다'
        return [[npm, 'install', '--prefix', str(folder), '--no-audit', '--no-fund', *spec.packages]], ''
    python = find_tool_python()
    if not python:
        return [], 'Python 3.10 이상이 필요합니다'
    venv_python = folder / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    return [[python, '-m', 'venv', str(folder / 'venv')],
            [str(venv_python), '-m', 'pip', 'install', '--disable-pip-version-check', *spec.packages]], ''


@contextlib.contextmanager
def _lock(spec: ToolSpec):
    """같은 도구를 동시에 설치하지 않음"""
    path = tools_home() / f'{spec.name}.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            os.close(os.open(str(path), os.O_CREAT | os.O_EXCL))
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > _STALE_LOCK_SECONDS:
                    path.unlink()
            time.sleep(1)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def _install(spec: ToolSpec, runner: Callable) -> str:
    """설치 후 실패 이유 반환 (성공하면 빈 문자열)"""
    folder = tool_dir(spec)
    commands, reason = _install_commands(spec, folder)
    if reason:
        return reason
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    print(f'[procodewave] {spec.name} {spec.version} 설치 중 ({folder})', file=sys.stderr)
    for command in commands:
        try:
            done = runner(command, capture_output=True, text=True, errors='replace',
                          timeout=_INSTALL_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f'설치 실패: {error}'
        if done.returncode != 0:
            tail = (done.stderr or done.stdout or '').strip().splitlines()
            return f'설치 실패: {tail[-1] if tail else done.returncode}'
    if not executable_path(spec, folder).exists():
        return '설치 후 실행 파일이 없습니다'
    (folder / '.ok').write_text(spec.version, encoding='utf-8')
    return ''


def ensure_tool(name: str, is_install_allowed: Optional[bool] = None,
                runner: Callable = subprocess.run) -> Tuple[Optional[Path], str]:
    """(실행 파일, 못 쓰는 이유). 설치 실패는 예외가 아님"""
    spec = TOOLS[name]
    if is_installed(spec):
        return executable_path(spec, tool_dir(spec)), ''
    if is_install_allowed is None:
        is_install_allowed = os.environ.get(AUTO_INSTALL_ENV) == '1'
    if not is_install_allowed:
        return None, f'{name} 미설치 (설치: pro-codewave tools install {name})'
    with _lock(spec):
        if not is_installed(spec):
            reason = _install(spec, runner)
            if reason:
                return None, f'{name}: {reason}'
    return executable_path(spec, tool_dir(spec)), ''
