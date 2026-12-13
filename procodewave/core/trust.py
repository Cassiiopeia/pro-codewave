"""The scanned repository is not trusted: settings it cannot set and files it cannot have executed."""
import copy
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TRUST_FLAG = '--trust-repo-config'
# keys that decide where code, diffs and API keys are sent
USER_ONLY_LLM_KEYS = ('api_key', 'api_key_env', 'base_url', 'engine', 'provider')


def is_user_only(key: str, value: Any) -> bool:
    """Values not accepted from repository config, such as `llm.base_url`. `provider: none` (LLM off) is allowed."""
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
    """A copy of the repository config without commands and LLM connection settings, plus the removed key names."""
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
    """An executable committed to the repository or placed at its root (the scanned code could plant it)."""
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
    """Stop Windows from running git.exe and the like from the current directory (the scanned repository) first."""
    os.environ.setdefault('NoDefaultCurrentDirectoryInExePath', '1')
