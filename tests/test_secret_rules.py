"""Dedicated token rules (#63). Values are fake and built at runtime so the file holds no token."""
import unittest

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer


def _findings(path: str, line: str) -> list:
    diff = f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n'
    ctx = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=[path], options={})
    return GenericAnalyzer().run(ctx)


def _rule_ids(path: str, line: str) -> list:
    return [f.rule_id for f in _findings(path, line)]


class GitLabTokenTest(unittest.TestCase):
    fake = 'glpat' + '-' + 'Ab3dEfGh1jKlMn0pQrSt'  # 20 characters after the prefix

    def test_reports_token(self):
        self.assertIn('generic.gitlab-token', _rule_ids('deploy.sh', f'TOKEN={self.fake}'))

    def test_ignores_short_look_alike(self):
        self.assertNotIn('generic.gitlab-token', _rule_ids('deploy.sh', f'TOKEN={self.fake[:-5]}'))

    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('docs/ci.md', f'token: {self.fake}') if f.rule_id == 'generic.gitlab-token']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake, findings[0].evidence)


class GoogleApiKeyTest(unittest.TestCase):
    fake = 'AI' + 'za' + 'SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q'  # 35 characters after the prefix

    def test_reports_key(self):
        self.assertIn('generic.google-api-key', _rule_ids('app/maps.js', f'const key = "{self.fake}";'))

    def test_ignores_short_look_alike(self):
        self.assertNotIn('generic.google-api-key', _rule_ids('app/maps.js', f'const key = "{self.fake[:20]}";'))

    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('README.md', f'key: {self.fake}') if f.rule_id == 'generic.google-api-key']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake, findings[0].evidence)


class NpmTokenTest(unittest.TestCase):
    fake = 'npm' + '_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'  # 36 characters after the prefix

    def test_reports_token_in_npmrc_and_python(self):
        self.assertIn('generic.npm-token', _rule_ids('.npmrc', f'//registry.npmjs.org/:_authToken={self.fake}'))
        self.assertIn('generic.npm-token', _rule_ids('publish.py', f'NPM_TOKEN = "{self.fake}"'))

    def test_ignores_short_look_alike(self):
        self.assertNotIn('generic.npm-token', _rule_ids('.npmrc', f'//registry.npmjs.org/:_authToken={self.fake[:14]}'))

    def test_reported_in_documents_and_masked(self):
        findings = [f for f in _findings('README.md', f'token: {self.fake}') if f.rule_id == 'generic.npm-token']
        self.assertEqual(len(findings), 1)
        self.assertNotIn(self.fake, findings[0].evidence)


if __name__ == '__main__':
    unittest.main()
