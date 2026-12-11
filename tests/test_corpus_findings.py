"""공개 저장소 실측에서 확인한 문제"""
import tempfile
import unittest
from pathlib import Path

from procodewave import tools
from procodewave.core.finding import Finding, lower_test_findings
from procodewave.core.pipeline import run_review
from tests.test_presets import _repo


class TestPathTest(unittest.TestCase):
    def severity(self, path):
        finding = Finding('generic.hardcoded-secret', 'high', 'security', path, 1, 'm')
        return lower_test_findings([finding])[0].severity

    def test_common_test_folders_are_lowered(self):
        for path in ('Tests/AuthTests.swift', 'example/integration_test/a_test.dart', 'spec/a_spec.rb',
                     'App/FooTests/Bar.kt', 'test/a.rb'):
            self.assertEqual(self.severity(path), 'low', path)

    def test_normal_code_stays_high(self):
        for path in ('src/contest/a.py', 'lib/latest/a.rb', 'src/inspector/a.go', 'lib/Specs.swift'):
            self.assertEqual(self.severity(path), 'high', path)


@unittest.skipUnless(tools.is_installed(tools.TOOLS['semgrep']), 'semgrep 미설치')
class MultiLineLocationTest(unittest.TestCase):
    def test_reports_the_dangerous_line_of_a_chain(self):
        text = ('fn f() {\n    let c = Client::builder()\n        .http3()\n'
                '        .danger_accept_invalid_certs(true)\n        .build();\n}\n')
        with tempfile.TemporaryDirectory() as folder:
            result = run_review(_repo(Path(folder), {'a.rs': text}), 'HEAD~1')
        self.assertEqual([(f.line, f.evidence) for f in result.findings], [(4, '.danger_accept_invalid_certs(true)')])
