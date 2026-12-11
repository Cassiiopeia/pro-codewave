import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.cli import main
from procodewave.git_ops import get_range_diff_text


def _git(repo, *args):
    r = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        capture_output=True, text=True, check=True,
    )
    return r.stdout.strip()


class RangeDiffTest(unittest.TestCase):
    def test_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            _git(tmp, "init")
            f = Path(tmp) / "A.java"
            f.write_text("class A {\n  void f() {\n  }\n}\n", encoding="utf-8")
            _git(tmp, "add", ".")
            _git(tmp, "commit", "-m", "c1")
            c1 = _git(tmp, "rev-parse", "HEAD")
            f.write_text("class A {\n  void f() {\n    String s = null; s.length();\n  }\n}\n", encoding="utf-8")
            _git(tmp, "commit", "-am", "c2")
            c2 = _git(tmp, "rev-parse", "HEAD")
            self.assertIn("String s = null; s.length();", get_range_diff_text(Path(tmp), c1, c2))
            rc = main(["check", "--repo-path", tmp, "--base", c1, "--head", c2, "--json"])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
