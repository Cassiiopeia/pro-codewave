"""검사 대상 저장소는 신뢰하지 않는다: 저장소가 정할 수 없는 설정과 실행할 수 없는 파일."""
import copy
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .profile import normalize_analyzers

TRUST_FLAG = '--trust-repo-config'
# 허용 목록: 저장소 설정에서 받는 값. 나머지(cmd, LLM 접속 정보 등)는 버림
REPO_LLM_KEYS = ('model', 'max_diff_chars')
REPO_ANALYZER_OPTIONS = ('config', 'exts', 'severity', 'category', 'timeout', 'append_files')


def is_user_only(key: str, value: Any) -> bool:
    """`llm.base_url` 처럼 저장소 설정에서 받지 않는 값. LLM 을 끄는 provider: none 은 허용."""
    if not key.startswith('llm.'):
        return False
    name = key.split('.', 1)[1]
    if name == 'provider' and str(value).lower() == 'none':
        return False
    return name not in REPO_LLM_KEYS


def _restrict_analyzers(specs: Any, found: List[str]) -> List[Dict[str, Any]]:
    # 분석기를 실행하는 쪽과 같은 해석기를 써서 표기 차이로 빠져나가지 못하게 함
    unreadable: List[str] = []
    kept: List[Dict[str, Any]] = []
    for name, options in normalize_analyzers(specs, unreadable):
        safe: Dict[str, Any] = {}
        for key, value in options.items():
            # semgrep config 는 저장소 안 규칙 파일은 허용, 원격 주소는 거부
            if key in REPO_ANALYZER_OPTIONS and not (key == 'config' and '://' in str(value)):
                safe[key] = value
            else:
                found.append(f'analyzers {key}')
        kept.append({**safe, 'name': name})
    if unreadable:
        found.append('analyzers (unreadable entry)')
    return kept


def restrict(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """저장소 설정에서 명령·LLM 접속 정보를 뺀 사본과, 뺀 키 이름."""
    clean = copy.deepcopy(data)
    found: List[str] = []
    if clean.get('analyzers'):
        clean['analyzers'] = _restrict_analyzers(clean['analyzers'], found)
    llm = clean.get('llm')
    if isinstance(llm, dict):
        for name in [n for n in llm if is_user_only(f'llm.{n}', llm[n])]:
            del llm[name]
            found.append(f'llm.{name}')
    elif llm:
        # 쌍 목록 같은 표기도 dict() 로 읽히므로 매핑이 아니면 통째로 버림
        del clean['llm']
        found.append('llm')
    paths = clean.get('paths')
    if isinstance(paths, dict):
        for prefix, sub in list(paths.items()):
            if isinstance(sub, dict):
                paths[prefix], nested = restrict(sub)
                found += nested
    return clean, sorted(set(found))


def is_outside_repo(path: Path, repo_root: Path) -> bool:
    """심볼릭 링크를 따라가면 저장소 밖인 파일 (러너의 비밀 파일을 읽게 할 수 있음)."""
    return not _is_inside(str(path), repo_root)


def _is_inside(path: str, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def _is_planted(path: Path, repo_root: Path) -> bool:
    if path.parent == repo_root:
        return True
    done = subprocess.run(['git', '-C', str(repo_root), 'ls-files', '--error-unmatch', '--', str(path)],
                          capture_output=True)
    return done.returncode == 0


def is_from_repo(executable: str, repo_root: Path) -> bool:
    """저장소에 커밋돼 있거나 저장소 루트에 놓인 실행 파일 (검사 대상이 심을 수 있음)."""
    root = Path(repo_root).resolve()
    literal = Path(os.path.abspath(executable))
    literal = literal.parent.resolve() / literal.name
    # 링크 자체와 링크가 가리키는 곳 모두 확인 (저장소 안 링크가 /bin/sh 를 가리킬 수 있음)
    return any(_is_inside(str(p.parent), root) and _is_planted(p, root)
               for p in (literal, Path(executable).resolve()))


def safe_which(name: str, repo_root: Optional[Path], path: Optional[str] = None) -> Optional[str]:
    found = shutil.which(name, path=path)
    if not found or (repo_root and is_from_repo(found, Path(repo_root))):
        return None
    # 상대 경로 PATH 항목: 실행 시 cwd 가 저장소로 바뀌므로 절대 경로로 고정
    return os.path.abspath(found)


def harden_process_environment() -> None:
    """Windows 가 현재 폴더(검사 대상 저장소)의 git.exe 등을 먼저 실행하지 않게 함."""
    os.environ.setdefault('NoDefaultCurrentDirectoryInExePath', '1')
