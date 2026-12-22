"""Dedicated token rules (#63). Values are fake and built at runtime so the file holds no token."""
import unittest

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer


def _findings(path: str, line: str) -> list:
    diff = f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n'
    ctx = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=[path], options={})
    return GenericAnalyzer().run(ctx)


class GitLabTokenTest(unittest.TestCase):
    fake = 'glpat' + '-' + 'Ab3dEfGh1jKlMn0pQrSt'  # 20 characters after the prefix


    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('docs/ci.md', f'token: {self.fake}') if f.rule_id == 'generic.gitlab-token']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake, findings[0].evidence)


class GoogleApiKeyTest(unittest.TestCase):
    fake = 'AI' + 'za' + 'SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q'  # 35 characters after the prefix


    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('README.md', f'key: {self.fake}') if f.rule_id == 'generic.google-api-key']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake, findings[0].evidence)


class StripeKeyTest(unittest.TestCase):
    fake_sk = 'sk' + '_live_' + 'Ab3dEfGh1jKlMn0pQrStUvWx'  # 24 characters after the prefix
    fake_rk = 'rk' + '_live_' + 'Ab3dEfGh1jKlMn0pQrStUvWx'


    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('README.md', f'key: {self.fake_sk}') if f.rule_id == 'generic.stripe-key']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake_sk, findings[0].evidence)


class NpmTokenTest(unittest.TestCase):
    fake = 'npm' + '_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'  # 36 characters after the prefix


    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('README.md', f'token: {self.fake}') if f.rule_id == 'generic.npm-token']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake, findings[0].evidence)


if __name__ == '__main__':
    unittest.main()
