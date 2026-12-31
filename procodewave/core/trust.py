"""The scanned repository is not trusted: settings it cannot set and files it cannot have executed."""
import copy
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .profile import normalize_analyzers

TRUST_FLAG = '--trust-repo-config'
# allowlist: what a repository config may set. Everything else (cmd, LLM connection etc.) is dropped
REPO_LLM_KEYS = ('model', 'max_diff_chars')
# not taken from a repository even with the trust flag: it decides how much of the code leaves the computer
ALWAYS_USER_LLM_KEYS = ('read_code',)
REPO_ANALYZER_OPTIONS = ('config', 'exts', 'severity', 'category', 'timeout', 'append_files')


def is_user_only(key: str, value: Any) -> bool:
    """Values not accepted from repository config, such as `llm.base_url`. `provider: none` (LLM off) is allowed."""
    if not key.startswith('llm.'):
        return False
    name = key.split('.', 1)[1]
    if name == 'provider' and str(value).lower() == 'none':
        return False
    return name not in REPO_LLM_KEYS


def drop_always_user_keys(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """A copy of a trusted repository config without the keys only a user may set, plus their names"""
    clean = dict(data)
    found: List[str] = []
    if isinstance(clean.get('llm'), dict):
        found += [f'llm.{name}' for name in clean['llm'] if name in ALWAYS_USER_LLM_KEYS]
        clean['llm'] = {k: v for k, v in clean['llm'].items() if k not in ALWAYS_USER_LLM_KEYS}
    if isinstance(clean.get('paths'), dict):
        paths = {}
        for prefix, sub in clean['paths'].items():
            if isinstance(sub, dict):
                sub, nested = drop_always_user_keys(sub)
                found += nested
            paths[prefix] = sub
        clean['paths'] = paths
    return clean, sorted(set(found))


def _restrict_analyzers(specs: Any, found: List[str]) -> List[Dict[str, Any]]:
    # same parser as the consumer, so no notation can slip past
    unreadable: List[str] = []
    kept: List[Dict[str, Any]] = []
    for name, options in normalize_analyzers(specs, unreadable):
        safe: Dict[str, Any] = {}
        for key, value in options.items():
            # semgrep config: a rule file in the repository is fine, a remote URL is not
            if key in REPO_ANALYZER_OPTIONS and not (key == 'config' and '://' in str(value)):
                safe[key] = value
            else:
                found.append(f'analyzers {key}')
        kept.append({**safe, 'name': name})
    if unreadable:
        found.append('analyzers (unreadable entry)')
    return kept


def restrict(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """A copy of the repository config without commands and LLM connection settings, plus the removed key names."""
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
        # dict() also reads pair lists, so anything but a mapping is dropped whole
        del clean['llm']
        found.append('llm')
    paths = clean.get('paths')
    if isinstance(paths, dict):
        for prefix, sub in list(paths.items()):
            if isinstance(sub, dict):
                paths[prefix], nested = restrict(sub)
                found += nested
    return clean, sorted(set(found))


def is_outside_repository(path: Path, repo_root: Path) -> bool:
    """A file that leaves the repository through a link (could expose files of the runner)."""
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


def is_from_repository(executable: str, repo_root: Path) -> bool:
    """An executable committed to the repository or placed at its root (the scanned code could plant it)."""
    root = Path(repo_root).resolve()
    literal = Path(os.path.abspath(executable))
    literal = literal.parent.resolve() / literal.name
    # check the link and its target (a link inside the repository may point to /bin/sh)
    return any(_is_inside(str(p.parent), root) and _is_planted(p, root)
               for p in (literal, Path(executable).resolve()))


def safe_which(name: str, repo_root: Optional[Path], path: Optional[str] = None) -> Optional[str]:
    found = shutil.which(name, path=path)
    if not found or (repo_root and is_from_repository(found, Path(repo_root))):
        return None
    # relative PATH entry: the tool runs with the repository as cwd, so pin the absolute path
    return os.path.abspath(found)


def harden_process_environment() -> None:
    """Stop Windows from running git.exe and the like from the current directory (the scanned repository) first."""
    os.environ.setdefault('NoDefaultCurrentDirectoryInExePath', '1')


def environment_for_tools(repo_root: Path, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Environment of a tool started inside the reviewed repository.

    PYTHONPATH entries that are empty, relative or inside the repository are dropped, so a
    Python based tool never imports modules from the code under review.
    """
    environment = {**os.environ, **(extra or {})}
    kept = [entry for entry in environment.pop('PYTHONPATH', '').split(os.pathsep)
            if os.path.isabs(entry) and is_outside_repository(Path(entry), repo_root)]
    if kept:
        environment['PYTHONPATH'] = os.pathsep.join(kept)
    return environment
