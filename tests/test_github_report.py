import os
import subprocess
import tempfile
import unittest

from diffguard import github_report as g


def _git(root, *a):
    subprocess.run(["git", "-C", root, "-c", "user.email=a@b", "-c", "user.name=t", *a],
                   check=True, capture_output=True)


class ResolveRange(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.root = self.d.name
        _git(self.root, "init", "-q")
        for i in range(2):
            open(os.path.join(self.root, "f.txt"), "w").write(str(i))
            _git(self.root, "add", "."); _git(self.root, "commit", "-qm", f"c{i}")
        _git(self.root, "tag", "v1", "HEAD~1")
        _git(self.root, "tag", "v2")

    def tearDown(self):
        self.d.cleanup()

    def test_pull_request(self):
        p = {"pull_request": {"base": {"sha": "aaa"}, "head": {"sha": "bbb"}}}
        self.assertEqual(g.resolve_range("pull_request", p, self.root), ("aaa", "bbb"))

    def test_push_zero_before(self):
        p = {"before": "0" * 40, "after": "HEAD"}
        self.assertEqual(g.resolve_range("push", p, self.root), ("v1", "HEAD"))

    def test_release_previous_tag(self):
        p = {"release": {"tag_name": "v2"}}
        self.assertEqual(g.resolve_range("release", p, self.root), ("v1", "v2"))

    def test_override(self):
        self.assertEqual(g.resolve_range("workflow_dispatch", {}, self.root, "x", "y"), ("x", "y"))


class Posting(unittest.TestCase):
    def test_sticky_updates_existing(self):
        calls = []

        def api(method, path, data=None):
            calls.append((method, path))
            if method == "GET":
                return [{"id": 1, "body": "x"}, {"id": 7, "body": g.MARKER + " old"}]
            return {"html_url": "u"}
        self.assertEqual(g.post_comment(api, "o/r", 3, "b"), "u")
        self.assertEqual(calls[-1], ("PATCH", "/repos/o/r/issues/comments/7"))

    def test_sticky_creates_when_missing(self):
        calls = []

        def api(method, path, data=None):
            calls.append((method, path))
            return [] if method == "GET" else {"html_url": "u"}
        g.post_comment(api, "o/r", 3, "b")
        self.assertEqual(calls[-1], ("POST", "/repos/o/r/issues/3/comments"))

    def test_truncate(self):
        out = g.truncate_body("a" * 1000, 200)
        self.assertLessEqual(len(out), 200)
        self.assertIn("truncated", out)
        self.assertEqual(g.truncate_body("abc", 200), "abc")


if __name__ == "__main__":
    unittest.main()
