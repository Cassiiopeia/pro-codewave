import unittest
from unittest import mock

from procodewave import llm_review as lr
from procodewave.ai.harness import load_cards
from procodewave.ai.judge import Session

META = {"repo": "sample", "branch": "feature/#12", "sha": "a" * 40, "subject": "fix x",
        "author": "Kim <k@x.com>", "changed_files": ["a.java", "b.jsp"]}

LLM_MD = """## 1. Change summary and impact
- **Changed files**: `a.java`

---

## 2. Side effects and defects

### [Defect 1] Missing null check
- **Location**: `a.java` (lines 1-2)
```java
x.foo(); // ❌
```

### [Defect 2] Second
- **Location**: `b.jsp` (lines 3-4)

### [Security concern 1] Permission bypass
- **Location**: `a.java` (lines 9-10)
"""

DIFF = ("diff --git a/a.java b/a.java\n--- a/a.java\n+++ b/a.java\n@@ -1 +1 @@\n-a\n+b\n"
        "diff --git a/b.jsp b/b.jsp\n--- a/b.jsp\n+++ b/b.jsp\n@@ -1 +1 @@\n-c\n+" + "d" * 500 + "\n"
        "diff --git a/c.xml b/c.xml\n--- a/c.xml\n+++ b/c.xml\n@@ -1 +1 @@\n-e\n+f\n")


class Fallback(unittest.TestCase):
    def _check(self, r):
        self.assertFalse(r["llm_used"])
        self.assertEqual((r["defect_count"], r["security_count"]), (0, 0))
        md = r["markdown"]
        self.assertIn("## 1. Change summary and impact", md)
        self.assertIn("## 2. Side effects and defects", md)
        self.assertIn("`a.java`, `b.jsp`", md)
        self.assertIn("STATIC-WARN-1", md)
        self.assertIn("Static analysis warnings", md)

    def test_no_key(self):
        called = []
        r = lr.review_commit(DIFF, "STATIC-WARN-1", META, http_post=lambda *a: called.append(1))
        self.assertEqual(called, [])
        self._check(r)


class SecretFiles(unittest.TestCase):
    def test_secret_files_are_not_sent(self):
        value = "value-" + "x" * 12
        diff = ("diff --git a/.env b/.env\n--- a/.env\n+++ b/.env\n@@ -0,0 +1 @@\n+API_KEY=" + value + "\n"
                "diff --git a/certs/server.pem b/certs/server.pem\n@@ -1 +1 @@\n+" + value + "\n" + DIFF)
        sent = []
        with mock.patch("shutil.which", return_value="/bin/tool"):
            lr.review_commit(diff, "evidence: API_KEY=" + value, META, engine="claude-cli",
                             cli_runner=lambda args, prompt, cwd: sent.append(prompt) or LLM_MD)
        self.assertNotIn(value, sent[0])
        self.assertIn("b/a.java", sent[0])
        # the other way to the model: whatever is asked through Session is masked there
        token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"  # built at run time, not a real token
        session = Session("claude-cli", "sonnet", lambda e, m, system, user, schema: sent.append(system + user) or ({}, {}))
        session.ask("material\ntoken = '" + token + "'", "library source: " + token, {})
        self.assertNotIn(token, sent[-1])
        self.assertEqual(12, len(load_cards()))


if __name__ == "__main__":
    unittest.main()
