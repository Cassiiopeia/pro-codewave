
# -*- coding: utf-8 -*-
import io
from dataclasses import dataclass
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

from procodewave import cli, hooks_install


@dataclass
class Finding:  # same shape as procodewave.core.finding.Finding (cli only needs asdict)
    rule_id: str
    severity: str
    category: str
    file: str
    line: int
    message: str


class FakeResult:
    def __init__(self, sevs):
        self.findings = [Finding(rule_id="r", severity=s, category="defect", file="a.py", line=1, message="m") for s in sevs]
        self.notes = []
        self.profile_name = "python"
        self.changed_files = ["a.py"]
        self.report_md = "# report"
        self.llm = None
        self.fail_on = "none"

    def count(self, min_severity="info"):
        order = ["info", "low", "medium", "high", "critical"]
        return sum(1 for f in self.findings if order.index(f.severity) >= order.index(min_severity))

    def to_sarif(self):
        return {"version": "2.1.0", "runs": []}


def run_cli(argv, result):
    calls = {}

    def fake(*a, **k):
        calls["a"], calls["k"] = a, k
        return result

    out, err = io.StringIO(), io.StringIO()
    with mock.patch("procodewave.cli._run_review", fake), \
            mock.patch("procodewave.cli.resolve_repo_root", lambda p=None: Path(".")), \
            redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), calls


class ReviewCmdTest(unittest.TestCase):
    def test_parse_and_pass_through(self):
        rc, out, calls = run_cli(
            ["review", "--base", "origin/main", "--head", "abc", "--staged", "--llm",
             "--llm-provider", "openai", "--llm-model", "m"], FakeResult([]))
        self.assertEqual(rc, 0)
        self.assertIn("# report", out)
        self.assertEqual(calls["a"][1:3], ("origin/main", "abc"))
        self.assertTrue(calls["k"]["staged"] and calls["k"]["use_llm"])
        self.assertEqual(calls["k"]["llm_opts"], {"provider": "openai", "model": "m"})

    def test_fail_on_thresholds(self):
        r = FakeResult(["medium"])
        self.assertEqual(run_cli(["review"], r)[0], 0)
        self.assertEqual(run_cli(["review", "--fail-on", "none"], r)[0], 0)
        self.assertEqual(run_cli(["review", "--fail-on", "findings"], r)[0], 1)
        self.assertEqual(run_cli(["review", "--fail-on", "medium"], r)[0], 1)
        self.assertEqual(run_cli(["review", "--fail-on", "high"], r)[0], 0)
        self.assertEqual(run_cli(["review", "--fail-on", "findings"], FakeResult([]))[0], 0)

    def test_formats_and_output_file(self):
        rc, out, _ = run_cli(["review", "--format", "sarif"], FakeResult([]))
        self.assertIn('"2.1.0"', out)
        rc, out, _ = run_cli(["review", "--format", "json"], FakeResult(["high"]))
        self.assertIn('"rule_id": "r"', out)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "o" / "r.md"
            run_cli(["review", "--output", str(p)], FakeResult([]))
            self.assertEqual(p.read_text(encoding="utf-8"), "# report")


def git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True)


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q")
        self.hook = self.repo / ".git" / "hooks" / "pre-push"

    def tearDown(self):
        self.tmp.cleanup()

    def test_install_uninstall(self):
        hooks_install.install_hook(self.repo, "high")
        txt = self.hook.read_text(encoding="utf-8")
        self.assertIn(hooks_install.MARKER, txt)
        self.assertIn('DG_FAIL_ON="high"', txt)
        if os.name != "nt":
            self.assertTrue(os.access(self.hook, os.X_OK))
        _, note = hooks_install.uninstall_hook(self.repo)
        self.assertFalse(self.hook.exists())

    def test_chain_and_restore_foreign_hook(self):
        self.hook.parent.mkdir(parents=True, exist_ok=True)
        self.hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        hooks_install.install_hook(self.repo)
        bak = self.hook.parent / hooks_install.BACKUP_NAME
        self.assertEqual(bak.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        self.assertIn(hooks_install.BACKUP_NAME, self.hook.read_text(encoding="utf-8"))
        hooks_install.install_hook(self.repo, "low")  # reinstall keeps backup
        self.assertTrue(bak.exists())
        hooks_install.uninstall_hook(self.repo)
        self.assertEqual(self.hook.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        self.assertFalse(bak.exists())

    def test_uninstall_leaves_foreign_hook(self):
        self.hook.parent.mkdir(parents=True, exist_ok=True)
        self.hook.write_text("#!/bin/sh\n", encoding="utf-8")
        hooks_install.uninstall_hook(self.repo)
        self.assertTrue(self.hook.exists())

    def test_respects_core_hooks_path(self):
        git(self.repo, "config", "core.hooksPath", ".githooks")
        hooks_install.install_hook(self.repo)
        self.assertTrue((self.repo / ".githooks" / "pre-push").exists())


class ProfileTest(unittest.TestCase):
    def test_init_rejects_unknown_profile(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            git(repo, "init", "-q")

            err = io.StringIO()

            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                with self.assertRaises(SystemExit) as exc:
                    cli.main([
                        "profile", "init",
                        "--repo-path", d,
                        "--profile", "pyhton"
                    ])

            self.assertEqual(exc.exception.code, 2)
            self.assertIn("pyhton", err.getvalue())
            self.assertFalse((repo / ".pro-codewave.yml").exists())

    def test_init_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            git(repo, "init", "-q")
            (repo / "a.py").write_text("x=1\n")
            git(repo, "add", ".")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["profile", "init", "--repo-path", d]), 0)
                text = (repo / ".pro-codewave.yml").read_text(encoding="utf-8")
                self.assertIn("profile: python", text)
                self.assertIn("  - ruff", text)
                self.assertEqual(cli.main(["profile", "init", "--repo-path", d]), 1)
                self.assertEqual(cli.main(["profile", "init", "--repo-path", d, "--force", "--profile", "go"]), 0)
                cli.main(["profile", "detect", "--repo-path", d])
            self.assertIn("profile: go", (repo / ".pro-codewave.yml").read_text(encoding="utf-8"))
            self.assertIn("profile: python", out.getvalue())


if __name__ == "__main__":
    unittest.main()
