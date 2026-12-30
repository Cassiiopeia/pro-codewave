
# -*- coding: utf-8 -*-
import io
from dataclasses import dataclass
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
            mock.patch("procodewave.cli.resolve_repository_root", lambda p=None: Path(".")), \
            redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), calls


class ReviewCmdTest(unittest.TestCase):

    def test_fail_on_thresholds(self):
        r = FakeResult(["medium"])
        self.assertEqual(run_cli(["review"], r)[0], 0)
        self.assertEqual(run_cli(["review", "--fail-on", "none"], r)[0], 0)
        self.assertEqual(run_cli(["review", "--fail-on", "findings"], r)[0], 1)
        self.assertEqual(run_cli(["review", "--fail-on", "medium"], r)[0], 1)
        self.assertEqual(run_cli(["review", "--fail-on", "high"], r)[0], 0)
        self.assertEqual(run_cli(["review", "--fail-on", "findings"], FakeResult([]))[0], 0)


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


    def test_foreign_hook_survives_install_and_uninstall(self):
        with self.subTest('chain and restore'):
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
        with self.subTest('uninstall leaves it'):
            self.hook.parent.mkdir(parents=True, exist_ok=True)
            self.hook.write_text("#!/bin/sh\n", encoding="utf-8")
            hooks_install.uninstall_hook(self.repo)
            self.assertTrue(self.hook.exists())


class ProfileTest(unittest.TestCase):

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
