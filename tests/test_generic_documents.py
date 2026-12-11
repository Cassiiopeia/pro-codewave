import unittest

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer


def _diff(path: str, line: str) -> str:
    return f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n'


def _rule_ids(path: str, line: str) -> list:
    ctx = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=_diff(path, line), changed_files=[path], options={})
    return [f.rule_id for f in GenericAnalyzer().run(ctx)]


class DocumentFileTest(unittest.TestCase):
    def test_code_rules_skip_documents(self):
        for line in ('subprocess.run(cmd, shell=True)', 'requests.get(url, verify=False)'):  # pro-codewave:ignore
            self.assertEqual(_rule_ids('README.md', line), [])
            self.assertTrue(_rule_ids('app/run.py', line))

    def test_secrets_still_reported_in_documents(self):
        token = 'ghp_' + 'a' * 36
        self.assertIn('generic.github-token', _rule_ids('docs/setup.md', f'token: {token}'))
