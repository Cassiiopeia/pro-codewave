#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Finds the repository root and the local cache directory that belongs to it."""

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

from procodewave.git_command import run_git
from procodewave.i18n import t
from procodewave.repository_files import SKIP_DIRS

_SCP_REMOTE_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(.+)$")
_BUILD_MANIFEST_NAMES = {
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "package.json",
    "pyproject.toml",
    "go.mod",
    "cargo.toml",
}


def resolve_repository_root(repo_path: Optional[str] = None) -> Path:
    start = Path(repo_path).resolve() if repo_path else Path.cwd().resolve()
    if start.is_file():
        start = start.parent
    res = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    if res.returncode == 0 and res.stdout.strip():
        return Path(res.stdout.strip()).resolve()
    if (start / ".git").exists():
        return start
    raise RuntimeError(t("Git repository root not found: {path}", path=start))


def get_procodewave_home() -> Path:
    env_home = (os.environ.get("PROCODEWAVE_HOME") or "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return Path.home() / ".pro-codewave"


def normalize_origin_url(raw_url: str) -> str:
    """Normalize SSH/HTTPS/credential-embedded Git remote URLs to host/org/repo."""
    url = (raw_url or "").strip()
    if not url:
        return ""

    if "://" in url:
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme == "file":
            path_part = (parsed.path or "").replace("\\", "/").strip("/")
            if path_part.lower().endswith(".git"):
                path_part = path_part[:-4]
            return path_part.lower()
        host = (parsed.hostname or "").lower()
        path_part = (parsed.path or "").strip("/")
        if path_part.lower().endswith(".git"):
            path_part = path_part[:-4]
        return f"{host}/{path_part}".strip("/").lower()

    m = _SCP_REMOTE_RE.match(url)
    if m and not (len(m.group(1)) == 1 and m.group(1).isalpha() and m.group(2).startswith(("\\", "/"))):
        host = m.group(1).lower()
        path_part = m.group(2).strip("/")
        if path_part.lower().endswith(".git"):
            path_part = path_part[:-4]
        return f"{host}/{path_part}".strip("/").lower()

    norm = url.replace("\\", "/").rstrip("/").lower()
    if norm.endswith(".git"):
        norm = norm[:-4]
    return norm


def get_layout_signature(repo_root: Path) -> str:
    """Return a deterministic module/build layout signature using Git-tracked HEAD entries only."""
    res = run_git(repo_root, ["ls-tree", "HEAD"])
    entries: List[str] = []
    if res.returncode == 0 and res.stdout.strip():
        for line in res.stdout.splitlines():
            # Format: <mode> <type> <hash>\t<name>
            if "\t" not in line:
                continue
            meta, name = line.split("\t", 1)
            parts = meta.split()
            obj_type = parts[1] if len(parts) >= 2 else ""
            if obj_type == "tree":
                if not name.startswith(".") and name not in SKIP_DIRS:
                    entries.append(f"d:{name}")
            elif name.lower() in _BUILD_MANIFEST_NAMES:
                entries.append(f"f:{name.lower()}")
    if not entries:
        return "nohead"
    return "|".join(sorted(entries))


def get_origin_url(repo_root: Path) -> str:
    res = run_git(repo_root, ["remote", "get-url", "origin"])
    return res.stdout.strip() if res.returncode == 0 else ""


def get_repository_cache_dir(repo_root: Path, index_dir: Optional[str] = None) -> Path:
    if index_dir:
        return Path(index_dir).expanduser().resolve()

    env_cache = (os.environ.get("PROCODEWAVE_CACHE_DIR") or "").strip()
    if env_cache:
        return Path(env_cache).expanduser().resolve()

    resolved = repo_root.resolve()
    raw_origin = get_origin_url(resolved)
    norm_origin = normalize_origin_url(raw_origin) if raw_origin else ""
    if norm_origin:
        layout_sig = get_layout_signature(resolved)
        digest = hashlib.sha1(f"{norm_origin}|{layout_sig}".encode("utf-8")).hexdigest()[:8]
        repo_label = norm_origin.rsplit("/", 1)[-1] or resolved.name
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", repo_label)
        return get_procodewave_home() / "cache" / f"{safe_name}_{digest}"

    norm = str(resolved).lower()
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:8]
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", resolved.name)
    return get_procodewave_home() / "cache" / f"{safe_name}_{digest}"
