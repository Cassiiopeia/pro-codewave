"""설정 3계층: 기본값 > 사용자(~/.pro-codewave/config.json) > 프로젝트(.pro-codewave.yml)"""
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


def load_effective_settings(repo_root: Path, profile_path: Optional[str] = None) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """(합친 설정, 읽은 파일 목록, 안내)"""
    user, user_source = load_user_config()
    project, project_source, notes = load_profile_data(repo_root, profile_path)
    return _merge(user, project), [s for s in (user_source, project_source) if s], notes
