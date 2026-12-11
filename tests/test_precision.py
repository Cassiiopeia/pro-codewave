"""공개 프로젝트에서 확인한 오탐"""
import unittest

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer
from procodewave.analyzers.java_web.consistency import _is_query_builder
from procodewave.analyzers.java_web.lints import lint_runtime_and_security
from procodewave.core.finding import Finding, lower_test_findings


def _diff(path: str, line: str) -> str:
    return f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n'


class PrecisionTest(unittest.TestCase):
    def test_mybatis_generator_condition_is_safe(self):
        self.assertEqual(lint_runtime_and_security(_diff('AMapper.xml', 'and ${criterion.condition}'))[1], [])
        self.assertTrue(lint_runtime_and_security(_diff('AMapper.xml', 'order by ${orderByClause}'))[1])

    def test_query_builder_is_not_a_core_call(self):
        self.assertTrue(_is_query_builder('example', 'createCriteria'))
        self.assertFalse(_is_query_builder('orderMapper', 'updateByExample'))

    def test_document_example_secret_is_ignored(self):
        diff = _diff('docs/config.rst', "SECRET_KEY = 'not-a-real-value-123'")  # pro-codewave:ignore
        context = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=['docs/config.rst'])
        self.assertEqual(GenericAnalyzer().run(context), [])

    def test_findings_in_tests_are_low(self):
        paths = {'tests/a.py': 'low', 'pkg/gin_test.go': 'low', 'src/test/java/A.java': 'low',
                 'src/main/java/A.java': 'high', 'src/latest/a.py': 'high'}
        for path, expected in paths.items():
            found = lower_test_findings([Finding('generic.tls-verify-disabled', 'high', 'security', path, 1, 'x')])
            self.assertEqual(found[0].severity, expected, path)
