"""Analyzer contract + small helpers shared by external-tool adapters."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from procodewave.core.finding import Finding
from procodewave.core.trust import safe_which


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


class Analyzer:
    """Protocol: subclass or duck-type `name`, `applies(profile, files)`, `run(ctx)`."""
    name = 'analyzer'

    def applies(self, profile: Any, changed_files: Sequence[str]) -> bool:
        return bool(changed_files)

    def run(self, ctx: AnalyzerContext) -> List[Finding]:  # pragma: no cover - interface
        raise NotImplementedError


def find_executable(name: str, repo_root: Path, is_trusted: bool = False) -> Optional[str]:
    """shutil.which, also checking <repo>/node_modules/.bin. 저장소가 심은 실행 파일은 신뢰할 때만."""
    guard = None if is_trusted else repo_root
    found = safe_which(name, guard)
    if found:
        return found
    local = os.path.join(str(repo_root), 'node_modules', '.bin')
    # 저장소 안 도구는 신뢰할 때만
    if is_trusted and os.path.isdir(local):
        return safe_which(name, guard, path=local)
    return None


def as_path_argument(path: str) -> str:
    """`-` 로 시작하는 파일 이름이 도구의 옵션으로 해석되지 않게 함."""
    return './' + path if path.startswith('-') else path


def run_process(args: Sequence[str], cwd: Path, timeout: int = 300,
                env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(list(args), cwd=str(cwd), capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout,
                              env={**os.environ, **env} if env else None)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'`{os.path.basename(args[0])}` {timeout}초 초과')
    except OSError as e:
        raise AnalyzerSkipped(f'`{args[0]}` 실행 불가: {e}')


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
        except ValueError:
            pass
    return p[2:] if p.startswith('./') else p


def chunks(items: Sequence[str], size: int = 80):
    for i in range(0, len(items), size):
        yield list(items[i:i + size])
