#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Git operations and local cache path resolution for pre-commit analysis."""

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from procodewave.core.trust import is_outside_repo
from procodewave.i18n import t

DIFF_EXCLUDE_ARGS = [
    "--",
    ".",
    ":(exclude)**/node_modules/**",
    ":(exclude)**/*.min.js",
    ":(exclude)**/*.min.css",
]

SKIP_DIRS = {".git", "node_modules", "target", "build", "dist", ".gradle", ".idea", "__pycache__"}
_MERGE_MASTER_INTO_RE = re.compile(r"^Merge branch\s+['\"][^'\"]+['\"]\s+into\s+(.+)$", re.I)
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

_file_lines_cache: Dict[tuple, List[str]] = {}


def run_git(repo_root: Path, args: List[str]) -> subprocess.CompletedProcess:
    # never run programs set in .git/config of a repository received as an archive
    if args[:1] in (["diff"], ["show"]):
        args = [args[0], "--no-ext-diff", "--no-textconv", *args[1:]]
    return subprocess.run(
        ["git", "-C", str(repo_root), "-c", "core.quotepath=false", "-c", "core.fsmonitor=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )


def git_grep(repo_root: Path, options: List[str], pattern: str, revision: Optional[str],
             pathspecs: List[str]) -> subprocess.CompletedProcess:
    """PCRE first (-E on macOS lacks \\b, \\s). Without PCRE, search broadly with -E and let the caller re-check"""
    tail = ([revision] if revision else []) + ["--", *pathspecs]
    result = run_git(repo_root, ["grep", *options, "-P", "-e", pattern, *tail])
    if result.returncode > 1:
        posix = pattern.replace(r"\b", "").replace(r"\s", "[[:space:]]")
        result = run_git(repo_root, ["grep", *options, "-E", "-e", posix, *tail])
    return result


def resolve_repo_root(repo_path: Optional[str] = None) -> Path:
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


def get_repo_cache_dir(repo_root: Path, index_dir: Optional[str] = None) -> Path:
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


def get_head_hash(repo_root: Path) -> str:
    res = run_git(repo_root, ["rev-parse", "HEAD"])
    return res.stdout.strip() if res.returncode == 0 else ""


def read_repo_lines(repo_root: Path, rel_path: str, commit_hash: Optional[str] = None) -> List[str]:
    norm_rel = rel_path.replace("\\", "/").lstrip("/")
    cache_key = (str(repo_root), commit_hash or "WORKTREE", norm_rel)
    if cache_key in _file_lines_cache:
        return _file_lines_cache[cache_key]
    if len(_file_lines_cache) > 512:
        _file_lines_cache.clear()

    if commit_hash:
        res = run_git(repo_root, ["show", f"{commit_hash}:{norm_rel}"])
        if res.returncode == 0:
            lines = res.stdout.splitlines()
            _file_lines_cache[cache_key] = lines
            return lines

    full_path = repo_root / norm_rel
    if full_path.exists() and full_path.is_file() and not is_outside_repo(full_path, repo_root):
        try:
            lines = full_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            _file_lines_cache[cache_key] = lines
            return lines
        except Exception:
            return []
    return []


def clear_file_cache() -> None:
    _file_lines_cache.clear()


def _diff_base_rev(repo_root: Path, commit_hash: str) -> str:
    parents = run_git(repo_root, ["rev-list", "--parents", "-n", "1", commit_hash]).stdout.split()
    parent_count = max(0, len(parents) - 1)
    if parent_count < 2:
        return f"{commit_hash}^1"
    subject = run_git(repo_root, ["log", "-1", "--format=%s", commit_hash]).stdout.strip()
    m = _MERGE_MASTER_INTO_RE.match(subject)
    if not m:
        return f"{commit_hash}^1"
    into_name = m.group(1).strip().strip("'\"").rsplit("/", 1)[-1].lower()
    if into_name in ("master", "main"):
        return f"{commit_hash}^1"
    return f"{commit_hash}^2"


def _is_binary(path: Path) -> bool:
    # same rule as git: a NUL byte near the start
    with path.open("rb") as handle:
        return b"\0" in handle.read(8000)


def _synthetic_untracked_diff(repo_root: Path) -> str:
    res = run_git(repo_root, ["ls-files", "--others", "--exclude-standard"])
    if res.returncode != 0 or not res.stdout.strip():
        return ""
    blocks: List[str] = []
    for raw_path in res.stdout.splitlines():
        rel = raw_path.strip().replace("\\", "/")
        if not rel:
            continue
        if any(part in SKIP_DIRS for part in Path(rel).parts):
            continue
        if rel.endswith((".min.js", ".min.css")):
            continue
        full = repo_root / rel
        if not full.is_file() or full.stat().st_size > 512 * 1024 or _is_binary(full):
            continue
        lines = read_repo_lines(repo_root, rel, None)
        if not lines:
            continue
        header = f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@"
        body = "\n".join(f"+{ln}" for ln in lines)
        blocks.append(f"{header}\n{body}\n")
    return "\n".join(blocks)


def get_range_diff_text(repo_root: Path, base: str, head: str) -> str:
    # a ref starting with `-` is read as a git option (--output can write files)
    if base.startswith("-") or head.startswith("-"):
        raise RuntimeError(t("A ref cannot start with `-`: {base} {head}", base=base, head=head))
    res = run_git(repo_root, ["diff", f"{base}...{head}", *DIFF_EXCLUDE_ARGS])
    if res.returncode != 0:
        res = run_git(repo_root, ["diff", base, head, *DIFF_EXCLUDE_ARGS])
    # distinct from an empty result (missing ref, shallow clone)
    if res.returncode != 0:
        reason = res.stderr.strip().splitlines()[0] if res.stderr.strip() else t("git diff failed")
        raise RuntimeError(t("Cannot compare the range: {base}...{head} ({reason})", base=base, head=head, reason=reason))
    return res.stdout or ""


def get_diff_text(
    repo_root: Path,
    mode: str = "pre-commit",
    commit_hash: Optional[str] = None,
    include_untracked: bool = True,
) -> str:
    if commit_hash:
        base = _diff_base_rev(repo_root, commit_hash)
        res = run_git(repo_root, ["diff", base, commit_hash, *DIFF_EXCLUDE_ARGS])
        if res.returncode == 0 and res.stdout:
            return res.stdout
        root_res = run_git(repo_root, ["show", "--format=", commit_hash, *DIFF_EXCLUDE_ARGS])
        return root_res.stdout or ""

    if mode == "staged":
        return run_git(repo_root, ["diff", "--cached", *DIFF_EXCLUDE_ARGS]).stdout or ""

    if mode == "working":
        diff_txt = run_git(repo_root, ["diff", *DIFF_EXCLUDE_ARGS]).stdout or ""
        if include_untracked:
            extra = _synthetic_untracked_diff(repo_root)
            if extra:
                diff_txt = f"{diff_txt}\n{extra}" if diff_txt else extra
        return diff_txt

    has_head = run_git(repo_root, ["rev-parse", "--verify", "HEAD"]).returncode == 0
    if has_head:
        diff_txt = run_git(repo_root, ["diff", "HEAD", *DIFF_EXCLUDE_ARGS]).stdout or ""
    else:
        diff_txt = run_git(repo_root, ["diff", "--cached", *DIFF_EXCLUDE_ARGS]).stdout or ""

    if include_untracked:
        extra = _synthetic_untracked_diff(repo_root)
        if extra:
            diff_txt = f"{diff_txt}\n{extra}" if diff_txt else extra
    return diff_txt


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


def iter_repo_files(repo_root: Path, suffixes: tuple) -> List[Path]:
    matched: List[Path] = []
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            if fname.endswith(suffixes) and not is_outside_repo(Path(root) / fname, repo_root):
                matched.append(Path(root) / fname)
    return matched
