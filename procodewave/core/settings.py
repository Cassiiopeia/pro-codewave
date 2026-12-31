"""Three setting layers: defaults > user (~/.pro-codewave/config.json) > project (.pro-codewave.yml)"""
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .. import i18n
from ..i18n import t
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
        raise ProfileError(t('{label}: JSON syntax error: {error}', label=path, error=error))
    if not isinstance(data, dict):
        raise ProfileError(t('{label}: the top level must be a mapping', label=path))
    return data, str(path)


def _apply_trust(project: Dict[str, Any], source: str, repo_root: Path, profile_path: Optional[str],
                 is_trusted: bool, notes: List[str]) -> Dict[str, Any]:
    if not source:
        return project
    # a file outside the repository passed with --profile is the user's own config
    if profile_path and trust.is_outside_repository(Path(source), repo_root) \
            and Path(repo_root).resolve() not in Path(os.path.abspath(source)).parents:
        return project
    clean, restricted = trust.restrict(project)
    if not restricted:
        return project
    keys = ', '.join(restricted)
    if is_trusted:
        trusted, dropped = trust.drop_always_user_keys(project)
        applied = ', '.join(key for key in restricted if key not in dropped)
        if applied:
            notes.append(t('Warning: trusted and applied {keys} from the repository config ({flag})',
                           keys=applied, flag=trust.TRUST_FLAG))
        if dropped:
            notes.append(t('Warning: ignored {keys} from the repository config: only your user config can set it '
                           '(`config set ... --global`)', keys=', '.join(dropped)))
        return trusted
    notes.append(t('Warning: ignored {keys} from the repository config. If you trust this repository use {flag}, '
                   'or put them in your user config (`config set ... --global`)', keys=keys, flag=trust.TRUST_FLAG))
    return clean


def load_effective_settings(repo_root: Path, profile_path: Optional[str] = None,
                            is_config_trusted: bool = False) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """(merged settings, files read, notes)"""
    user, user_source = load_user_config()
    project, project_source, notes = load_profile_data(repo_root, profile_path)
    project = _apply_trust(project, project_source, repo_root, profile_path, is_config_trusted, notes)
    return _merge(user, project), [s for s in (user_source, project_source) if s], notes


def resolve_language(flag: Optional[str] = None, repo_root: Optional[Path] = None,
                     profile_path: Optional[str] = None) -> str:
    """--lang > PROCODEWAVE_LANG > repository file > user config > en.

    `lang` only picks the wording, so it is safe to take from the scanned repository.
    Broken files are skipped here; the command that loads them reports the error."""
    project: Dict[str, Any] = {}
    user: Dict[str, Any] = {}
    if repo_root:
        try:
            project = load_profile_data(repo_root, profile_path)[0]
        except (ProfileError, OSError, UnicodeError):  # unreadable project profile: continue with the other layers
            pass
    try:
        user = load_user_config()[0]
    except (ProfileError, OSError, UnicodeError):  # unreadable user config: the language falls back to the default
        pass
    return i18n.choose(flag, os.environ.get(i18n.ENV_VAR), project.get('lang'), user.get('lang'))
