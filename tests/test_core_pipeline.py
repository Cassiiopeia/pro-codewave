import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.analyzers.versions import load_catalog
from procodewave.core import pipeline


def _git(root, *a):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=t", *a],
                   check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.root = Path(self.d.name)
        _git(self.root, "init", "-q", "-b", "main")
        (self.root / "README.txt").write_text("hi\n")
        _git(self.root, "add", "."); _git(self.root, "commit", "-qm", "init")
        _git(self.root, "checkout", "-qb", "feature")

    def tearDown(self):
        self.d.cleanup()

    def commit_file(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        _git(self.root, "add", "."); _git(self.root, "commit", "-qm", "c " + rel)


class PipelineTests(Repo):
    def test_generic_secret_found_with_line_and_masked_evidence(self):
        self.commit_file("app/conf.py", 'import os\n\npassword = "hunter2hunter2"\n')  # pro-codewave:ignore
        res = pipeline.run_review(self.root, None)
        hits = [f for f in res.findings if f.rule_id == "generic.hardcoded-secret"]
        self.assertEqual(len(hits), 1)
        self.assertEqual((hits[0].file, hits[0].line, hits[0].severity, hits[0].category),
                         ("app/conf.py", 3, "high", "security"))
        self.assertNotIn("hunter2hunter2", hits[0].evidence)
        self.assertEqual(res.profile_name, "python")
        self.assertEqual(res.changed_files, ["app/conf.py"])
        self.assertNotIn("hunter2hunter2", res.report_md)
        self.assertIn("**1. ", res.report_md)
        self.assertEqual(res.count("high"), 1)
        self.assertEqual(res.count("critical"), 0)

    def test_version_rules_report_the_broken_sample_and_not_the_correct_one(self):
        for index, rule in enumerate(load_catalog()):
            for kind, expected in (("catches", 1), ("allows", 0)):
                with self.subTest(rule=rule["id"], kind=kind):
                    for rel, text in rule["samples"][kind].items():
                        self.commit_file(f"{index}-{kind}/{rel}", text)
                    res = pipeline.run_review(self.root, "HEAD~" + str(len(rule["samples"][kind])))
                    hits = [f for f in res.findings if f.rule_id == "version." + rule["id"]]
                    self.assertEqual(len(hits), expected)
                    if hits:
                        self.assertIn(rule["url"], hits[0].message)


if __name__ == "__main__":
    unittest.main()
