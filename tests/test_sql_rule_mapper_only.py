import tempfile
import unittest
from pathlib import Path

from procodewave.analyzers.java_web.lints import lint_runtime_and_security

LINE = '<destination>${LOG_STASH_HOST}:4560</destination>'


def _diff(path: str, line: str) -> str:
    return f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +2 @@\n+{line}\n'


def _security_count(root_tag: str, path: str, line: str) -> int:
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / path
        target.write_text(f'<{root_tag}>\n{line}\n</{root_tag}>\n', encoding='utf-8')
        return len(lint_runtime_and_security(_diff(path, line), Path(folder))[1])


class SqlRuleTargetTest(unittest.TestCase):
    def test_non_mapper_xml_is_ignored(self):
        self.assertEqual(_security_count('configuration', 'logback-spring.xml', LINE), 0)

    def test_mapper_xml_is_reported(self):
        self.assertEqual(_security_count('mapper', 'UserMapper.xml', 'ORDER BY ${sort}'), 1)
