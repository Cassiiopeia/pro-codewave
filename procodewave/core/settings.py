"""설정 3계층: 기본값 > 사용자(~/.pro-codewave/config.json) > 프로젝트(.pro-codewave.yml)"""
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import trust
from .profile import ProfileError, load_profile_data


def user_config_path() -> Path:
    home = os.environ.get('PROCODEWAVE_HOME') or str(Path.home() / '.pro-codewave')
    return Path(home) / 'config.json'


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        is_both_mapping = isinstance(value, dict) and isinstance(merged.get(key), dict)
        merged[key] = _merge(merged[key], value) if is_both_mapping else value
    return merged


def load_user_config() -> Tuple[Dict[str, Any], str]:
    path = user_config_path()
    if not path.is_file():
        return {}, ''
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except ValueError as error:
        raise ProfileError(f'{path}: JSON 구문 오류: {error}')
    if not isinstance(data, dict):
        raise ProfileError(f'{path}: 최상위는 매핑이어야 합니다')
    return data, str(path)


def _apply_trust(project: Dict[str, Any], source: str, repo_root: Path, profile_path: Optional[str],
                 is_trusted: bool, notes: List[str]) -> Dict[str, Any]:
    if not source:
        return project
    # 저장소 밖 파일을 --profile 로 지정했으면 사용자 본인의 설정
    if profile_path and trust.is_outside_repo(Path(source), repo_root) \
            and Path(repo_root).resolve() not in Path(os.path.abspath(source)).parents:
        return project
    clean, restricted = trust.restrict(project)
    if not restricted:
        return project
    keys = ', '.join(restricted)
    if is_trusted:
        notes.append(f'경고: 저장소 설정의 {keys} 을(를) 신뢰해 적용했습니다 ({trust.TRUST_FLAG})')
        return project
    notes.append(f'경고: 저장소 설정의 {keys} 은(는) 무시했습니다. 믿을 수 있는 저장소라면 {trust.TRUST_FLAG}, '
                 '또는 사용자 설정(`config set ... --global`)을 쓰세요')
    return clean


def load_effective_settings(repo_root: Path, profile_path: Optional[str] = None,
                            trust_repo_config: bool = False) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """(합친 설정, 읽은 파일 목록, 안내)"""
    user, user_source = load_user_config()
    project, project_source, notes = load_profile_data(repo_root, profile_path)
    project = _apply_trust(project, project_source, repo_root, profile_path, trust_repo_config, notes)
    return _merge(user, project), [s for s in (user_source, project_source) if s], notes
