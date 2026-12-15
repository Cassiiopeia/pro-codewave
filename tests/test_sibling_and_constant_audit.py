"""run_sibling_and_constant_audit: calls missing from one of several changed sibling files, and where new constants are used"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.analyzers.java_web.audit import run_sibling_and_constant_audit


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True)


class SiblingAndConstantAudit(unittest.TestCase):
    def test_reports_missing_calls_and_constant_usage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "src" / "main" / "java" / "app"
            package.mkdir(parents=True)
            (package / "AHandler.java").write_text("class AHandler {\n  void run() {\n    audit.log();\n  }\n}\n")
            (package / "BHandler.java").write_text("class BHandler {\n  void run() {\n    audit.log();\n  }\n}\n")
            (package / "CHandler.java").write_text("class CHandler {\n  void run() {\n    other.noop();\n  }\n}\n")
            (package / "Status.java").write_text("class Status {\n  static final int STATUS_DONE = 1;\n}\n")
            _git(root, "init", "-q")
            _git(root, "add", ".")
            diff_text = "+++ b/Status.java\n+  static final int STATUS_DONE = 1;\n"
            changed = ["src/main/java/app/AHandler.java", "src/main/java/app/BHandler.java", "src/main/java/app/CHandler.java"]
            audit = run_sibling_and_constant_audit(root, diff_text, changed)
        self.assertEqual(1, len(audit["sibling_diffs"]))
        self.assertEqual("src/main/java/app/*.java", audit["sibling_diffs"][0]["group"])
        self.assertEqual([("audit.log", ["AHandler.java", "BHandler.java"], ["CHandler.java"])],
                         [(d["call"], d["present_in"], d["missing_in"]) for d in audit["sibling_diffs"][0]["diffs"]])
        self.assertEqual(["STATUS_DONE"], sorted(audit["constant_refs"]))
        self.assertTrue(audit["constant_refs"]["STATUS_DONE"][0].startswith("src/main/java/app/Status.java"))


if __name__ == "__main__":
    unittest.main()
