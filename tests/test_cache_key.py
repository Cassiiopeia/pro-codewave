#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for portable shared cache key generation and CLI cache-dir."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from procodewave.git_ops import (
    get_layout_signature,
    get_repo_cache_dir,
    normalize_origin_url,
)


def _git(cwd: Path, *args: str) -> None:
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res


class TestCacheKeyAndCli(unittest.TestCase):
    def test_normalize_origin_url_equivalence_and_secret_strip(self):
        urls = [
            "https://github.com/acme/widget.git",
            "https://oauth2:glpat-SECRET123@github.com/acme/widget.git/",
            "http://user:pass@github.com:8080/acme/widget",
            "git@github.com:acme/widget.git",
            "ssh://git@github.com/acme/widget.git",
        ]
        normalized = [normalize_origin_url(u) for u in urls]
        for n in normalized:
            self.assertEqual(n, "github.com/acme/widget")
            self.assertNotIn("SECRET123", n)
            self.assertNotIn("oauth2", n)

    def test_shared_cache_key_ignores_untracked_and_separates_layouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            previous_home = os.environ.get("PROCODEWAVE_HOME")
            os.environ["PROCODEWAVE_HOME"] = str(tmp_path / "cb_home")
            try:
                repo1 = tmp_path / "widget_j25_1"
                repo2 = tmp_path / "widget_j25_3"
                repo3 = tmp_path / "widget_es9"
                for r, remote in [
                    (repo1, "https://github.com/acme/widget.git"),
                    (repo2, "git@github.com:acme/widget.git"),
                    (repo3, "git@github.com:acme/widget.git"),
                ]:
                    r.mkdir()
                    _git(r, "init")
                    _git(r, "config", "user.email", "test@example.com")
                    _git(r, "config", "user.name", "Tester")
                    _git(r, "remote", "add", "origin", remote)
                    (r / "pom.xml").write_text("<project/>", encoding="utf-8")
                    (r / "src").mkdir()
                    (r / "src" / "Main.java").write_text("class Main {}", encoding="utf-8")
                    if r == repo3:
                        (r / "proj_ES9ProcModule").mkdir()
                        (r / "proj_ES9ProcModule" / "App.java").write_text("class App {}", encoding="utf-8")
                    _git(r, "add", ".")
                    _git(r, "commit", "-m", "init")

                # Untracked directory must NOT change layout signature or cache key
                (repo1 / "tmp_untracked_dir").mkdir()
                (repo1 / "tmp_untracked_dir" / "notes.txt").write_text("hi", encoding="utf-8")

                self.assertEqual(get_layout_signature(repo1), get_layout_signature(repo2))
                self.assertNotEqual(get_layout_signature(repo1), get_layout_signature(repo3))

                c1 = get_repo_cache_dir(repo1)
                c2 = get_repo_cache_dir(repo2)
                c3 = get_repo_cache_dir(repo3)

                self.assertEqual(c1, c2)
                self.assertNotEqual(c1, c3)
                self.assertTrue(c1.name.startswith("widget_"))

                # Explicit overrides take precedence
                custom = tmp_path / "custom_cache"
                self.assertEqual(get_repo_cache_dir(repo1, str(custom)), custom.resolve())

                # CLI cache-dir subcommand returns exact same path
                proc = subprocess.run(
                    [sys.executable, "-m", "procodewave", "cache-dir", "--repo-path", str(repo1)],
                    cwd=str(PKG_ROOT),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(Path(proc.stdout.strip()), c1)
            finally:
                os.environ.pop("PROCODEWAVE_HOME", None)
                if previous_home:
                    os.environ["PROCODEWAVE_HOME"] = previous_home


if __name__ == "__main__":
    unittest.main()
