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


    def test_sinks_report_failure_and_overflow(self):
        with self.subTest('sarif 500 raises'):
            with self.assertRaises(RuntimeError):
                s.upload_sarif(FakeApi(fail=500), "o/r", "sha", "r", {})
        with self.subTest('inline cap and overflow'):
            diff = "--- a/f\n+++ b/f\n@@ -0,0 +1,40 @@\n" + "+l\n" * 40
            fs = [F(file="f", line=i, rule=f"R{i}") for i in range(1, 41)]
            api = FakeApi()
            r = s.post_pr_review(api, "o/r", 1, "sha", fs, diff, "sum")
            self.assertEqual(r["inline"], 30)
            self.assertEqual(len(r["overflow"]), 10)


if __name__ == "__main__":
    unittest.main()
