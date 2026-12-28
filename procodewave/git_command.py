#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Runs git without the programs a scanned repository could set in its own config."""

import subprocess
from pathlib import Path
from typing import List, Optional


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


def get_head_hash(repo_root: Path) -> str:
    res = run_git(repo_root, ["rev-parse", "HEAD"])
    return res.stdout.strip() if res.returncode == 0 else ""
