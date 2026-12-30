#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lists and reads the files of a repository, never one outside it."""

import os
from pathlib import Path
from typing import Dict, List, Optional

from procodewave.core.lines import split_lines
from procodewave.core.trust import is_outside_repository
from procodewave.git_command import run_git

SKIP_DIRS = {".git", "node_modules", "target", "build", "dist", ".gradle", ".idea", "__pycache__"}
_file_lines_cache: Dict[tuple, List[str]] = {}


def read_repository_lines(repo_root: Path, rel_path: str, commit_hash: Optional[str] = None) -> List[str]:
    norm_rel = rel_path.replace("\\", "/").lstrip("/")
    cache_key = (str(repo_root), commit_hash or "WORKTREE", norm_rel)
    if cache_key in _file_lines_cache:
        return _file_lines_cache[cache_key]
    if len(_file_lines_cache) > 512:
        _file_lines_cache.clear()

    if commit_hash:
        res = run_git(repo_root, ["show", f"{commit_hash}:{norm_rel}"])
        if res.returncode == 0:
            lines = split_lines(res.stdout)
            _file_lines_cache[cache_key] = lines
            return lines

    full_path = repo_root / norm_rel
    if full_path.exists() and full_path.is_file() and not is_outside_repository(full_path, repo_root):
        try:
            lines = split_lines(full_path.read_text(encoding="utf-8", errors="ignore"))
            _file_lines_cache[cache_key] = lines
            return lines
        except Exception:
            return []
    return []


def iter_repository_files(repo_root: Path, suffixes: tuple) -> List[Path]:
    matched: List[Path] = []
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            if fname.endswith(suffixes) and not is_outside_repository(Path(root) / fname, repo_root):
                matched.append(Path(root) / fname)
    return matched


def find_webapp_dirs(repo_root: Path) -> List[Path]:
    """Discover frontend web root directories dynamically."""
    webapp_dirs: List[Path] = []
    if not repo_root or not repo_root.exists():
        return webapp_dirs

    candidates = [
        repo_root / "src" / "main" / "webapp",
        repo_root / "WebContent",
    ]
    for cand in candidates:
        if cand.exists() and cand.is_dir() and cand not in webapp_dirs:
            webapp_dirs.append(cand)

    for root, dirs, _ in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        p = Path(root)
        if p.name == "webapp" and p.parent.name == "main" and p.parent.parent.name == "src":
            if p not in webapp_dirs:
                webapp_dirs.append(p)
        elif p.name == "WebContent" and (p / "WEB-INF").exists():
            if p not in webapp_dirs:
                webapp_dirs.append(p)
    return webapp_dirs
