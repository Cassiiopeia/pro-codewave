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
# 이보다 오래 갱신 없는 잠금은 죽은 프로세스의 것 (명령 시작마다 갱신하므로 timeout 보다 크게)
_STALE_LOCK_SECONDS = _INSTALL_TIMEOUT_SECONDS + 300
# 자동 설치 실패 후 다시 시도하지 않는 시간
_RETRY_AFTER_SECONDS = 3600


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    kind: str  # python | node | go
    packages: Tuple[str, ...]


TOOLS = {spec.name: spec for spec in (
    ToolSpec('semgrep', '1.189.0', 'python', ('semgrep==1.189.0',)),
    ToolSpec('ruff', '0.17.7', 'python', ('ruff==0.17.7',)),
    ToolSpec('bandit', '1.9.4', 'python', ('bandit[sarif]==1.9.4',)),
    ToolSpec('eslint', '10.16.0', 'node', ('eslint@10.16.0', 'eslint-plugin-security@4.2.1',
                                           '@microsoft/eslint-formatter-sarif@3.1.0')),
    ToolSpec('gosec', '2.30.0', 'go', ('github.com/securego/gosec/v2/cmd/gosec@v2.30.0',)),
)}


def tools_home() -> Path:
    return Path(os.environ.get('PROCODEWAVE_HOME') or Path.home() / '.pro-codewave') / 'tools'


def tool_dir(spec: ToolSpec) -> Path:
    return tools_home() / f'{spec.name}-{spec.version}'


def executable_path(spec: ToolSpec, folder: Path) -> Path:
    is_windows = os.name == 'nt'
    if spec.kind == 'node':
        return folder / 'node_modules' / '.bin' / (spec.name + ('.cmd' if is_windows else ''))
    if spec.kind == 'go':
        return folder / 'bin' / (spec.name + ('.exe' if is_windows else ''))
    return folder / 'venv' / ('Scripts' if is_windows else 'bin') / (spec.name + ('.exe' if is_windows else ''))


def interpreter_path(folder: Path) -> Path:
    return folder / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def is_installed(spec: ToolSpec) -> bool:
    folder = tool_dir(spec)
    # venv 의 파이썬이 사라졌으면(업그레이드 등) 다시 설치 대상
    is_runnable = spec.kind != 'python' or interpreter_path(folder).exists()
    return is_runnable and (folder / '.ok').is_file() and executable_path(spec, folder).exists()


def find_tool_python() -> Optional[str]:
    """도구 venv 를 만들 3.10 이상 파이썬"""
    if sys.version_info >= _MINIMUM_TOOL_PYTHON:
        return sys.executable
    check = f'import sys; sys.version_info >= {_MINIMUM_TOOL_PYTHON} or sys.exit(1)'
    for name in ('python3.13', 'python3.12', 'python3.11', 'python3.10', 'python3', 'python'):
        found = shutil.which(name)
        if found and subprocess.run([found, '-c', check], capture_output=True).returncode == 0:
            return found
    return _find_with_windows_launcher(check)


def _find_with_windows_launcher(check: str) -> Optional[str]:
    """Windows: PATH 에 없는 버전은 py 런처로 찾음"""
    launcher = shutil.which('py') if os.name == 'nt' else None
    if not launcher:
        return None
    done = subprocess.run([launcher, '-3', '-c', check + '; print(sys.executable)'],
                          capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def missing_requirement(spec: ToolSpec) -> str:
    """설치에 필요한 것이 없으면 그 이유"""
    if spec.kind == 'node' and not shutil.which('npm'):
        return 'Node(npm) 가 필요합니다'
    if spec.kind == 'go' and not shutil.which('go'):
        return 'Go 가 필요합니다'
    if spec.kind == 'python' and not find_tool_python():
        return 'Python 3.10 이상이 필요합니다'
    return ''


def _install_commands(spec: ToolSpec, folder: Path) -> Tuple[list, str]:
    """(실행할 명령들, 못 하는 이유)"""
    reason = missing_requirement(spec)
    if reason:
        return [], reason
    if spec.kind == 'node':
        return [[shutil.which('npm'), 'install', '--prefix', str(folder), '--no-audit', '--no-fund',
                 '--fetch-retries=1', *spec.packages]], ''
    if spec.kind == 'go':
        return [[shutil.which('go'), 'install', *spec.packages]], ''
    python = find_tool_python()
    return [[python, '-m', 'venv', str(folder / 'venv')],
            [str(interpreter_path(folder)), '-m', 'pip', 'install', '--disable-pip-version-check',
             '--retries', '1', '--timeout', '15', *spec.packages]], ''


@contextlib.contextmanager
def _lock(spec: ToolSpec):
    """같은 도구를 동시에 설치하지 않음"""
    path = tools_home() / f'{spec.name}.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    is_waiting_announced = False
    while True:
        try:
            os.close(os.open(str(path), os.O_CREAT | os.O_EXCL))
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > _STALE_LOCK_SECONDS:
                    path.unlink()
            if not is_waiting_announced:
                print(f'[procodewave] {spec.name}: 다른 설치가 끝나기를 기다리는 중 ({path})', file=sys.stderr)
                is_waiting_announced = True
            time.sleep(1)
    try:
        yield path
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def _failure_reason(output: str) -> str:
    lines = [line for line in output.strip().splitlines() if 'A complete log' not in line]
    return lines[-1] if lines else ''


def _recent_failure(spec: ToolSpec) -> str:
    marker = tools_home() / f'{spec.name}-{spec.version}.failed'
    with contextlib.suppress(OSError):
        if time.time() - marker.stat().st_mtime < _RETRY_AFTER_SECONDS:
            return marker.read_text(encoding='utf-8')
    return ''


def _install(spec: ToolSpec, runner: Callable, lock: Path) -> str:
    """설치 후 실패 이유 반환 (성공하면 빈 문자열)"""
    folder = tool_dir(spec)
    commands, reason = _install_commands(spec, folder)
    if reason:
        return reason
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    print(f'[procodewave] {spec.name} {spec.version} 설치 중 ({folder})', file=sys.stderr)
    for command in commands:
        # 잠금 갱신: 살아 있는 설치를 오래된 잠금으로 보지 않게
        with contextlib.suppress(OSError):
            os.utime(str(lock))
        try:
            # GOBIN: go 도구도 설치 폴더 안에만 설치
            done = runner(command, cwd=str(folder), capture_output=True, text=True, errors='replace',
                          timeout=_INSTALL_TIMEOUT_SECONDS, env=dict(os.environ, GOBIN=str(folder / 'bin')))
        except (OSError, subprocess.TimeoutExpired) as error:
            return f'설치 실패: {error}'
        if done.returncode != 0:
            return f'설치 실패: {_failure_reason(done.stderr or done.stdout or "") or done.returncode}'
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
    # 값을 주지 않으면 자동 설치: 최근 실패는 다시 시도하지 않음
    is_automatic = is_install_allowed is None
    if is_automatic:
        is_install_allowed = os.environ.get(AUTO_INSTALL_ENV) == '1'
    if not is_install_allowed:
        return None, f'{name} 미설치 (설치: pro-codewave tools install {name})'
    failure = _recent_failure(spec) if is_automatic else ''
    if failure:
        return None, f'{name}: {failure} (다시 시도: pro-codewave tools install {name})'
    with _lock(spec) as lock:
        if not is_installed(spec):
            reason = _install(spec, runner, lock)
            marker = tools_home() / f'{spec.name}-{spec.version}.failed'
            if reason:
                marker.write_text(reason, encoding='utf-8')
                return None, f'{name}: {reason}'
            with contextlib.suppress(OSError):
                marker.unlink()
    return executable_path(spec, tool_dir(spec)), ''
