import unittest

from procodewave import llm_review as lr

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


class Recorder:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def __call__(self, url, headers, payload):
        self.calls.append((url, headers, payload))
        return self.resp


def anthropic_resp(text):
    return {"content": [{"type": "text", "text": text}]}


def openai_resp(text):
    return {"choices": [{"message": {"content": text}}]}


class Providers(unittest.TestCase):
    def test_anthropic_request_and_counts(self):
        rec = Recorder(anthropic_resp(LLM_MD))
        r = lr.review_commit(DIFF, "static hints", META, api_key="k", http_post=rec)
        url, headers, payload = rec.calls[0]
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers["x-api-key"], "k")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(payload["model"], "claude-sonnet-4-5")
        self.assertEqual(payload["max_tokens"], 8000)
        self.assertIn("Self-rebuttal", payload["system"])
        user = payload["messages"][0]["content"]
        self.assertIn("static hints", user)
        self.assertIn("a.java", user)
        self.assertIn("+b", user)
        self.assertTrue(r["llm_used"])
        self.assertEqual(r["defect_count"], 2)
        self.assertEqual(r["security_count"], 1)
        self.assertTrue(r["markdown"].startswith("## 1. Change summary and impact"))

    def test_anthropic_custom_base_and_model(self):
        rec = Recorder(anthropic_resp(LLM_MD))
        lr.review_commit(DIFF, "", META, api_key="k", model="m1", base_url="http://gw/", http_post=rec)
        self.assertEqual(rec.calls[0][0], "http://gw/v1/messages")
        self.assertEqual(rec.calls[0][2]["model"], "m1")

    def test_openai_request_and_counts(self):
        rec = Recorder(openai_resp(LLM_MD))
        r = lr.review_commit(DIFF, "", META, provider="openai", api_key="sk", http_post=rec)
        url, headers, payload = rec.calls[0]
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer sk")
        self.assertEqual(payload["model"], "gpt-4.1")
        self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
        self.assertEqual((r["defect_count"], r["security_count"], r["llm_used"]), (2, 1, True))

    def test_openai_compatible_base_url(self):
        rec = Recorder(openai_resp(LLM_MD))
        lr.review_commit(DIFF, "", META, provider="openai", api_key="sk",
                         base_url="http://local:8000/v1", http_post=rec)
        self.assertEqual(rec.calls[0][0], "http://local:8000/v1/chat/completions")


class Parsing(unittest.TestCase):
    def test_no_defects(self):
        md = "## 1. Change summary and impact\n- x\n\n---\n\n## 2. Side effects and defects\n\nNo defects found\n"
        r = lr.review_commit(DIFF, "", META, api_key="k", http_post=Recorder(anthropic_resp(md)))
        self.assertEqual((r["defect_count"], r["security_count"], r["llm_used"]), (0, 0, True))

    def test_preamble_and_fence_stripped(self):
        r = lr.review_commit(DIFF, "", META, api_key="k",
                             http_post=Recorder(anthropic_resp("```markdown\n" + LLM_MD.strip() + "\n```")))
        self.assertTrue(r["markdown"].startswith("## 1."))
        self.assertNotIn("```markdown", r["markdown"])
        self.assertEqual(r["defect_count"], 2)
        r = lr.review_commit(DIFF, "", META, api_key="k",
                             http_post=Recorder(anthropic_resp("Here is the review.\n\n" + LLM_MD)))
        self.assertTrue(r["markdown"].startswith("## 1."))

    def test_inline_mentions_not_counted(self):
        md = LLM_MD + "\nMentioned in text `### [Defect 9]`\n  ### [Defect 8] indented\n"
        r = lr.review_commit(DIFF, "", META, api_key="k", http_post=Recorder(anthropic_resp(md)))
        self.assertEqual(r["defect_count"], 2)


class Truncation(unittest.TestCase):
    def test_file_boundary(self):
        out = lr.truncate_diff(DIFF, 300)
        self.assertIn("diff --git a/a.java", out)
        self.assertNotIn("diff --git a/b.jsp", out)
        self.assertNotIn("diff --git a/c.xml", out)  # nothing after first dropped file
        self.assertIn("b.jsp", out.split("omitted")[-1])
        self.assertIn("c.xml", out.split("omitted")[-1])

    def test_no_truncation_when_small(self):
        self.assertEqual(lr.truncate_diff(DIFF, 10 ** 6), DIFF)

    def test_oversized_first_file_cut(self):
        out = lr.truncate_diff(DIFF, 50)
        self.assertTrue(out.startswith("diff --git a/a.java"))
        self.assertIn("b.jsp", out)

    def test_applied_in_request(self):
        rec = Recorder(anthropic_resp(LLM_MD))
        lr.review_commit(DIFF, "", META, api_key="k", max_diff_chars=300, http_post=rec)
        user = rec.calls[0][2]["messages"][0]["content"]
        self.assertNotIn("d" * 100, user)
        self.assertIn("omitted", user)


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

    def test_http_failure(self):
        def boom(*a):
            raise RuntimeError("down")
        self._check(lr.review_commit(DIFF, "STATIC-WARN-1", META, api_key="k", http_post=boom))

    def test_malformed_response(self):
        self._check(lr.review_commit(DIFF, "STATIC-WARN-1", META, api_key="k",
                                     http_post=Recorder({"unexpected": 1})))
        self._check(lr.review_commit(DIFF, "STATIC-WARN-1", META, api_key="k",
                                     http_post=Recorder(anthropic_resp("no sections here"))))

    def test_unknown_provider(self):
        self._check(lr.review_commit(DIFF, "STATIC-WARN-1", META, provider="foo", api_key="k",
                                     http_post=Recorder({})))


if __name__ == "__main__":
    unittest.main()
