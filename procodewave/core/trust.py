"""검사 대상 저장소는 신뢰하지 않는다: 저장소가 정할 수 없는 설정과 실행할 수 없는 파일."""
import copy
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TRUST_FLAG = '--trust-repo-config'
# 코드·diff·API 키가 어디로 가는지 정하는 키
USER_ONLY_LLM_KEYS = ('api_key', 'api_key_env', 'base_url', 'engine', 'provider')


def is_user_only(key: str, value: Any) -> bool:
    """`llm.base_url` 처럼 저장소 설정에서 받지 않는 값. LLM 을 끄는 provider: none 은 허용."""
    name = key.split('.', 1)[1] if key.startswith('llm.') else ''
    if name == 'provider' and str(value).lower() == 'none':
        return False
    return name in USER_ONLY_LLM_KEYS


def _drop_commands(node: Any, found: List[str]) -> Any:
    if isinstance(node, dict):
        if 'cmd' in node:
            found.append('analyzers cmd')
        return {k: _drop_commands(v, found) for k, v in node.items() if k != 'cmd'}
    if isinstance(node, list):
        return [_drop_commands(v, found) for v in node]
    return node


def restrict(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """저장소 설정에서 명령·LLM 접속 정보를 뺀 사본과, 뺀 키 이름."""
    clean = copy.deepcopy(data)
    found: List[str] = []
    if 'analyzers' in clean:
        clean['analyzers'] = _drop_commands(clean['analyzers'], found)
    llm = clean.get('llm')
    if isinstance(llm, dict):
        for name in [n for n in llm if is_user_only(f'llm.{n}', llm[n])]:
            del llm[name]
            found.append(f'llm.{name}')
    paths = clean.get('paths')
    if isinstance(paths, dict):
        for prefix, sub in list(paths.items()):
            if isinstance(sub, dict):
                paths[prefix], nested = restrict(sub)
                found += nested
    return clean, sorted(set(found))


def _is_inside(path: str, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def is_from_repo(executable: str, repo_root: Path) -> bool:
    """저장소에 커밋돼 있거나 저장소 루트에 놓인 실행 파일 (검사 대상이 심을 수 있음)."""
    if not _is_inside(executable, repo_root):
        return False
    path = Path(executable).resolve()
    if path.parent == Path(repo_root).resolve():
        return True
    done = subprocess.run(['git', '-C', str(repo_root), 'ls-files', '--error-unmatch', '--', str(path)],
                          capture_output=True)
    return done.returncode == 0


def safe_which(name: str, repo_root: Optional[Path], path: Optional[str] = None) -> Optional[str]:
    found = shutil.which(name, path=path)
    if found and repo_root and is_from_repo(found, Path(repo_root)):
        return None
    return found


def harden_process_environment() -> None:
    """Windows 가 현재 폴더(검사 대상 저장소)의 git.exe 등을 먼저 실행하지 않게 함."""
    os.environ.setdefault('NoDefaultCurrentDirectoryInExePath', '1')
