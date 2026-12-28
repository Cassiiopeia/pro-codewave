#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reads the diff to review: a range, one commit, the index or the working tree."""

import re
from pathlib import Path
from typing import List, Optional

from procodewave.git_command import run_git
from procodewave.i18n import t
from procodewave.repository_files import SKIP_DIRS, read_repository_lines

DIFF_EXCLUDE_ARGS = [
    "--",
    ".",
    ":(exclude)**/node_modules/**",
    ":(exclude)**/*.min.js",
    ":(exclude)**/*.min.css",
]
_MERGE_MASTER_INTO_RE = re.compile(r"^Merge branch\s+['\"][^'\"]+['\"]\s+into\s+(.+)$", re.I)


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
        lines = read_repository_lines(repo_root, rel, None)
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
    should_include_untracked: bool = True,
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
        if should_include_untracked:
            extra = _synthetic_untracked_diff(repo_root)
            if extra:
                diff_txt = f"{diff_txt}\n{extra}" if diff_txt else extra
        return diff_txt

    has_head = run_git(repo_root, ["rev-parse", "--verify", "HEAD"]).returncode == 0
    if has_head:
        diff_txt = run_git(repo_root, ["diff", "HEAD", *DIFF_EXCLUDE_ARGS]).stdout or ""
    else:
        diff_txt = run_git(repo_root, ["diff", "--cached", *DIFF_EXCLUDE_ARGS]).stdout or ""

    if should_include_untracked:
        extra = _synthetic_untracked_diff(repo_root)
        if extra:
            diff_txt = f"{diff_txt}\n{extra}" if diff_txt else extra
    return diff_txt
