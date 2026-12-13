import gzip
import base64
import json
import unittest
from types import SimpleNamespace as NS

from procodewave import github_sinks as s

DIFF = """diff --git a/src/A.java b/src/A.java
--- a/src/A.java
+++ b/src/A.java
@@ -10,3 +10,4 @@ class A {
 ctx
+added
-removed
 ctx2
@@ -50,1 +51,2 @@
 x
+y
diff --git a/old.txt b/old.txt
--- a/old.txt
+++ /dev/null
@@ -1,1 +0,0 @@
-gone
"""


def F(file="src/A.java", line=11, rule="R1", sev="high"):
    return NS(rule_id=rule, severity=sev, category="defect", file=file, line=line,
              message="msg", evidence="code()", analyzer="t")


class FakeApi:
    def __init__(self, comments=None, fail=None):
        self.calls, self.comments, self.fail = [], comments or [], fail

    def __call__(self, method, path, data=None):
        self.calls.append((method, path, data))
        if self.fail and method == "POST":
            e = RuntimeError("x"); e.code = self.fail; raise e
        if method == "GET":
            return self.comments if "page=1" in path else []
        return {"html_url": "u"}


class Sinks(unittest.TestCase):
    def test_hunk_mapping(self):
        m = s.parse_diff_lines(DIFF)
        self.assertEqual(m["src/A.java"], {10, 11, 12, 51, 52})
        self.assertNotIn("old.txt", m)

    def test_inside_vs_outside(self):
        api = FakeApi()
        r = s.post_pr_review(api, "o/r", 1, "sha", [F(line=11), F(line=30, rule="R2")], DIFF, "sum")
        self.assertEqual(r["inline"], 1)
        self.assertEqual([o.rule_id for o in r["overflow"]], ["R2"])
        post = [c for c in api.calls if c[0] == "POST"][0]
        self.assertEqual(post[2]["event"], "COMMENT")
        self.assertEqual(post[2]["comments"][0]["side"], "RIGHT")
        self.assertIn("<!-- procodewave:R1:src/A.java:11 -->", post[2]["comments"][0]["body"])
        self.assertIn("src/A.java:30", post[2]["body"])

    def test_marker_dedup(self):
        api = FakeApi(comments=[{"body": "x <!-- procodewave:R1:src/A.java:11 -->"}])
        r = s.post_pr_review(api, "o/r", 1, "sha", [F(line=11)], DIFF, "sum")
        self.assertEqual((r["inline"], r["duplicates"], r["posted"]), (0, 1, False))
        self.assertFalse([c for c in api.calls if c[0] == "POST"])

    def test_sarif_403_skips(self):
        note = s.upload_sarif(FakeApi(fail=403), "o/r", "sha", "refs/heads/m", {"runs": []})
        self.assertIn("skipped", note)

    def test_sarif_payload_gzip(self):
        api = FakeApi()
        s.upload_sarif(api, "o/r", "sha", "refs/heads/m", {"a": 1})
        d = api.calls[0][2]
        self.assertEqual(json.loads(gzip.decompress(base64.b64decode(d["sarif"]))), {"a": 1})
        self.assertEqual(d["commit_sha"], "sha")

    def test_sarif_500_raises(self):
        with self.assertRaises(RuntimeError):
            s.upload_sarif(FakeApi(fail=500), "o/r", "sha", "r", {})

    def test_inline_cap_and_overflow(self):
        diff = "--- a/f\n+++ b/f\n@@ -0,0 +1,40 @@\n" + "+l\n" * 40
        fs = [F(file="f", line=i, rule=f"R{i}") for i in range(1, 41)]
        api = FakeApi()
        r = s.post_pr_review(api, "o/r", 1, "sha", fs, diff, "sum")
        self.assertEqual(r["inline"], 30)
        self.assertEqual(len(r["overflow"]), 10)

    def test_check_run_conclusion_and_403(self):
        api = FakeApi()
        self.assertEqual(s.sync_check_run(api, "o/r", "sha", [F(sev="low")], "high"), "neutral")
        self.assertEqual(s.sync_check_run(api, "o/r", "sha", [F(sev="high")], "high"), "failure")
        self.assertEqual(s.sync_check_run(api, "o/r", "sha", [], "high"), "success")
        self.assertEqual(s.sync_check_run(FakeApi(fail=403), "o/r", "sha", [], "high"), "")


if __name__ == "__main__":
    unittest.main()
