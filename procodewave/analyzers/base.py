"""Analyzer contract + small helpers shared by external-tool adapters."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from procodewave.core.finding import Finding
from procodewave.core.trust import safe_which, environment_for_tools
from procodewave.i18n import t


class AnalyzerSkipped(Exception):
    """Raised from run() when the analyzer cannot run here (tool missing etc.). Becomes an info note."""


@dataclass
class AnalyzerContext:
    repo_root: Path
    base: Optional[str]
    head: Optional[str]
    diff_text: str
    changed_files: List[str]
    options: Dict[str, Any] = field(default_factory=dict)
    cache_dir: Optional[Path] = None
    commit_hash: Optional[str] = None  # None => read file contents from the working tree
    target_label: str = ''
    extras: Dict[str, str] = field(default_factory=dict)  # analyzer name -> extra markdown detail
    is_trusted: bool = False  # --trust-repo-config
    notes: List[str] = field(default_factory=list)  # shown under skipped checks


class Analyzer:
    """Protocol: subclass or duck-type `name`, `applies(profile, files)`, `run(ctx)`."""
    name = 'analyzer'

    def applies(self, profile: Any, changed_files: Sequence[str]) -> bool:
        return bool(changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:  # pragma: no cover - interface
        raise NotImplementedError


def find_executable(name: str, repo_root: Path, is_trusted: bool = False) -> Optional[str]:
    """shutil.which, also checking <repo>/node_modules/.bin. Executables planted by the repo only when trusted."""
    guard = None if is_trusted else repo_root
    found = safe_which(name, guard)
    if found:
        return found
    local = os.path.join(str(repo_root), 'node_modules', '.bin')
    # tools inside the repository only when trusted
    if is_trusted and os.path.isdir(local):
        return safe_which(name, guard, path=local)
    return None


def as_path_argument(path: str) -> str:
    """Keep a file name starting with `-` from being read as an option."""
    return './' + path if path.startswith('-') else path


def run_process(args: Sequence[str], cwd: Path, timeout: int = 300,
                env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(list(args), cwd=str(cwd), capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout,
                              env=environment_for_tools(cwd, env))
    except subprocess.TimeoutExpired:
        raise RuntimeError(t('`{name}` exceeded {seconds} seconds', name=os.path.basename(args[0]), seconds=timeout))
    except OSError as e:
        raise AnalyzerSkipped(t('Cannot run `{name}`: {error}', name=args[0], error=e))


def normalize_path(repo_root: Path, uri: str) -> str:
    """file:// URI or absolute/relative path -> repo-relative posix path."""
    from urllib.parse import unquote, urlparse
    p = uri or ''
    if p.startswith('file:'):
        u = urlparse(p)
        p = unquote(u.path)
        if os.name == 'nt' and len(p) > 2 and p[0] == '/' and p[2] == ':':
            p = p[1:]
    p = p.replace('\\', '/')
    if os.path.isabs(p) or (len(p) > 1 and p[1] == ':'):
        try:
            p = os.path.relpath(p, str(repo_root)).replace('\\', '/')
        except ValueError:  # different drive on Windows: keep the absolute path
            pass
    return p[2:] if p.startswith('./') else p


def chunks(items: Sequence[str], size: int = 80):
    for i in range(0, len(items), size):
        yield list(items[i:i + size])
