import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave.analyzers import command as cmd_mod
from procodewave.analyzers import get_analyzer
from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.java_web import convert_report
from procodewave.core import pipeline, sinks
from procodewave.core.diffutil import make_excluder, parse_diff
from procodewave.core.finding import Finding
from procodewave.core.profile import detect_profile_name, resolve_profile


def _git(root, *a):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=t", *a],
                   check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.root = Path(self.d.name)
        # PC 에 설치된 분석 도구의 영향을 받지 않게 빈 홈 사용
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        environment = mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': home.name, 'PROCODEWAVE_AUTO_INSTALL': '0'})
        environment.start()
        self.addCleanup(environment.stop)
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

    def test_env_placeholder_not_flagged(self):
        self.commit_file("a.py", 'password = "${DB_PASSWORD}"\nx = 1\n')
        res = pipeline.run_review(self.root, "main")
        self.assertEqual([f for f in res.findings if f.analyzer == "generic"], [])

    def test_absent_tool_adds_note_and_does_not_crash(self):
        self.commit_file("a.py", "x = 1\n")
        with mock.patch("procodewave.analyzers.base.shutil.which", return_value=None):
            res = pipeline.run_review(self.root, "main")
        self.assertTrue(any("ruff" in n and "미설치" in n for n in res.notes), res.notes)
        self.assertTrue(any("bandit" in n for n in res.notes))

    def test_unknown_analyzer_note(self):
        self.commit_file("a.py", "x = 1\n")
        (self.root / ".pro-codewave.json").write_text(json.dumps({"analyzers": ["nope", "generic"]}))
        res = pipeline.run_review(self.root, "main")
        self.assertTrue(any("nope" in n for n in res.notes))

    def test_exclude_and_paths_override(self):
        self.commit_file("vendor/x.py", 'token_secret = "abcdefgh12345"\n')  # pro-codewave:ignore
        self.commit_file("svc/web/a.js", 'const api_key = "abcdefgh12345";\n')  # pro-codewave:ignore
        (self.root / ".pro-codewave.json").write_text(json.dumps({
            "exclude": ["vendor/**"], "profile": "python",
            "paths": {"svc/web": {"profile": "node", "analyzers": ["generic"]}},
            "fail_on": "high"}))
        res = pipeline.run_review(self.root, "main")
        self.assertEqual(res.changed_files, ["svc/web/a.js"])
        self.assertEqual(res.profile_name, "node")
        self.assertEqual(res.fail_on, "high")
        self.assertEqual([f.file for f in res.findings], ["svc/web/a.js"])

    def test_default_base_skips_branch_equal_head(self):
        _git(self.root, "checkout", "-q", "main")
        self.commit_file("a.py", "x = 1\n")
        self.assertEqual(pipeline.default_base(self.root), "HEAD~1")
        _git(self.root, "checkout", "-q", "feature")
        self.assertEqual(pipeline.default_base(self.root), "main")

    def test_staged_mode(self):
        (self.root / "k.py").write_text('-----BEGIN RSA PRIVATE KEY-----\n')  # pro-codewave:ignore
        _git(self.root, "add", "k.py")
        res = pipeline.run_review(self.root, None, staged=True)
        self.assertEqual([f.rule_id for f in res.findings], ["generic.private-key"])
        self.assertEqual(res.findings[0].severity, "critical")


class ProfileTests(Repo):
    def test_autodetect_by_ext_and_skeleton(self):
        self.assertEqual(detect_profile_name(self.root, ["a.py", "b.py", "c.js"]), "python")
        self.assertEqual(detect_profile_name(self.root, ["a.go"]), "go")
        self.assertEqual(detect_profile_name(self.root, ["a.rs"]), "rust")
        self.assertEqual(detect_profile_name(self.root, ["a.md"]), "generic")
        (self.root / "package.json").write_text("{}")
        self.assertEqual(detect_profile_name(self.root, ["README.md"]), "node")
        (self.root / "pom.xml").write_text("<project/>")
        self.assertEqual(detect_profile_name(self.root, ["conf/mapper.xml", "web/a.js"]), "java-web")
        (self.root / "App.csproj").write_text("<Project/>")
        self.assertEqual(detect_profile_name(self.root, ["Program.cs"]), "dotnet")

    def test_yaml_or_json_loading(self):
        (self.root / ".pro-codewave.json").write_text(json.dumps(
            {"profile": "go", "analyzers": ["generic", {"semgrep": {"config": "p/x"}}], "fail_on": "medium"}))
        p = resolve_profile(self.root, ["a.py"])
        self.assertEqual(p.name, "go")
        self.assertEqual(p.analyzers, [("generic", {}), ("semgrep", {"config": "p/x"})])
        self.assertEqual(p.fail_on, "medium")
        try:
            import yaml  # noqa: F401
        except ImportError:
            return
        (self.root / ".pro-codewave.json").unlink()
        (self.root / ".pro-codewave.yml").write_text("profile: auto\nanalyzers:\n  - java-web: {joern: false}\n  - generic\n")
        p = resolve_profile(self.root, ["a.py"])
        self.assertEqual(p.analyzers, [("java-web", {"joern": False}), ("generic", {})])

    def test_auto_defaults(self):
        p = resolve_profile(self.root, ["a.py"])
        self.assertEqual([a for a, _ in p.analyzers], ["generic", "ruff", "bandit"])


class SarifTests(unittest.TestCase):
    def test_shape(self):
        res = pipeline.ReviewResult(
            findings=[Finding("r1", "high", "security", "a/b.py", 3, "msg", end_line=5, evidence="x", analyzer="t"),
                      Finding("r2", "low", "style", "", 0, "no loc")],
            notes=[], profile_name="python", changed_files=["a/b.py"], report_md="")
        s = res.to_sarif()
        self.assertEqual(s["version"], "2.1.0")
        run = s["runs"][0]
        self.assertEqual(run["tool"]["driver"]["name"], "procodewave")
        self.assertEqual({r["id"] for r in run["tool"]["driver"]["rules"]}, {"r1", "r2"})
        r0, r1 = run["results"]
        self.assertEqual(r0["level"], "error")
        reg = r0["locations"][0]["physicalLocation"]
        self.assertEqual(reg["artifactLocation"]["uri"], "a/b.py")
        self.assertEqual((reg["region"]["startLine"], reg["region"]["endLine"]), (3, 5))
        self.assertEqual(run["tool"]["driver"]["rules"][0]["properties"]["security-severity"], "8.0")
        self.assertNotIn("locations", r1)
        self.assertEqual(r1["level"], "note")
        json.dumps(s)

    def test_sink_writes_files(self):
        res = pipeline.ReviewResult([], [], "generic", [], "# md\n")
        with tempfile.TemporaryDirectory() as d:
            sinks.emit("sarif", res, os.path.join(d, "o", "r.sarif"))
            sinks.emit("markdown", res, os.path.join(d, "r.md"))
            self.assertEqual(json.load(open(os.path.join(d, "o", "r.sarif")))["version"], "2.1.0")
            self.assertEqual(open(os.path.join(d, "r.md"), encoding="utf-8").read(), "# md\n")
        with self.assertRaises(ValueError):
            sinks.emit("nope", res)


class DedupTests(unittest.TestCase):
    def test_dedup_keeps_most_severe_per_key(self):
        out = pipeline.dedup([
            Finding("r", "low", "defect", "a", 1, "m", analyzer="x"),
            Finding("r", "high", "defect", "a", 1, "m", analyzer="y"),
            Finding("r", "low", "defect", "a", 2, "m"),
            Finding("q", "low", "defect", "a", 1, "m"),
        ])
        self.assertEqual(len(out), 3)
        self.assertEqual((out[0].severity, out[0].analyzer), ("high", "y"))


class CommandTests(unittest.TestCase):
    SARIF = {"runs": [{"tool": {"driver": {"rules": [
        {"id": "S101", "properties": {"security-severity": "8.1"}}]}},
        "results": [
            {"ruleId": "S101", "level": "warning", "message": {"text": "assert"},
             "locations": [{"physicalLocation": {"artifactLocation": {"uri": "file:///r/src/a.py"},
                                                 "region": {"startLine": 4, "endLine": 4}}}]},
            {"ruleId": "E1", "level": "error", "message": {"text": "other"},
             "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/other.py"}, "region": {"startLine": 1}}}]},
        ]}]}

    def test_parse_sarif(self):
        root = Path("/r") if os.name != "nt" else Path("C:/r")
        f = cmd_mod.parse_sarif(self.SARIF, Path("/r"), "bandit")
        self.assertEqual(f[0].severity, "high")
        self.assertEqual(f[0].category, "security")
        self.assertEqual(f[1].severity, "high")
        self.assertEqual(f[1].file, "src/other.py")
        f = cmd_mod.parse_sarif(self.SARIF, Path("/r"), "ruff", severity="low", category="style")
        self.assertEqual({(x.severity, x.category) for x in f}, {("low", "style")})

    def test_text_regex_and_json_lines(self):
        rx = r'^(?P<file>.+?):(?P<line>\d+):\d+: (?P<severity>warning|error)(?:\[(?P<rule>[^\]]+)\])?: (?P<message>.*)$'
        f = cmd_mod.parse_text_regex("src/a.rs:3:5: warning[clippy::x]: unused\nnoise\n", rx, Path("."), "c")
        self.assertEqual((f[0].file, f[0].line, f[0].rule_id, f[0].severity), ("src/a.rs", 3, "clippy::x", "medium"))
        f = cmd_mod.parse_json_lines('{"file":"a.c","line":2,"message":"m","rule":"R","severity":"error"}\nbad\n', Path("."), "j")
        self.assertEqual((f[0].file, f[0].severity), ("a.c", "high"))

    def test_runs_command_and_filters_to_changed_files(self):
        script = ("import json,sys;print(json.dumps({'runs':[{'results':["
                  "{'ruleId':'X','level':'warning','message':{'text':'m'},'locations':[{'physicalLocation':"
                  "{'artifactLocation':{'uri':'a.py'},'region':{'startLine':2}}}]},"
                  "{'ruleId':'Y','level':'warning','message':{'text':'m'},'locations':[{'physicalLocation':"
                  "{'artifactLocation':{'uri':'zzz.py'},'region':{'startLine':2}}}]}]}]}))")
        with tempfile.TemporaryDirectory() as d:
            an = get_analyzer("command")
            ctx = AnalyzerContext(Path(d), None, None, "", ["a.py"],
                                  options={"cmd": [sys.executable, "-c", script], "append_files": False})
            out = an.run(ctx)
        self.assertEqual([(f.rule_id, f.line) for f in out], [("X", 2)])

    def test_preset_registry(self):
        for name in ("ruff", "bandit", "eslint", "gosec", "cargo-clippy", "semgrep", "generic", "java-web"):
            self.assertIsNotNone(get_analyzer(name), name)
        self.assertIsNone(get_analyzer("zzz"))
        self.assertFalse(get_analyzer("ruff").applies(None, ["a.go"]))


class JavaWebConvertTests(unittest.TestCase):
    def test_convert(self):
        diff = ("diff --git a/D.java b/D.java\n--- a/D.java\n+++ b/D.java\n@@ -1,1 +1,3 @@\n a\n+int x = (int) req.getSession().getAttribute(\"k\");\n+String getFoo(){}\n")
        report = {
            "runtime_warnings": [{"type": "SESSION_NPE_UNBOXING", "code_snippet": "int x = (int) req.getSession().getAttribute(\"k\");", "message": "npe"}],
            "security_warnings": [{"type": "SQL_INJECTION_HINT", "location": "m.xml:7", "snippet": "${a}", "message": "sqli"}],
            "call_inconsistencies": [{"file": "A.java", "line": 9, "core_call": "a()", "missing_call": "b()", "branch": "if", "snippet": "a();"}],
            "unread_dto_getters": [{"dto_file": "D.java", "getter_name": "getFoo", "field_name": "foo", "message": "unused"}],
        }
        f = convert_report(report, parse_diff(diff))
        by = {x.rule_id: x for x in f}
        self.assertEqual((by["java-web.session-npe-unboxing"].file, by["java-web.session-npe-unboxing"].line), ("D.java", 2))
        self.assertEqual((by["java-web.sql-injection-hint"].severity, by["java-web.sql-injection-hint"].line), ("high", 7))
        self.assertEqual(by["java-web.unread-dto-getter"].line, 3)
        self.assertEqual(len(f), 4)


class DiffUtilTests(unittest.TestCase):
    def test_hunk_line_numbers_and_exclude(self):
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,2 +10,3 @@\n c\n+n1\n-o\n+n2\n"
                "diff --git a/g.py b/g.py\ndeleted file mode 100644\n--- a/g.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n")
        fs = parse_diff(diff)
        self.assertEqual(fs[0].added, [(11, "n1"), (12, "n2")])
        self.assertTrue(fs[1].deleted)
        ex = make_excluder(["**/vendor/**", "*.min.js"])
        self.assertTrue(ex("a/vendor/x.py") and ex("vendor/x.py") and ex("a/b.min.js"))
        self.assertFalse(ex("a/b.js"))


if __name__ == "__main__":
    unittest.main()
