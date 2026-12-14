"""여러 언어: 혼합 변경, 추가 규칙"""
import tempfile
import unittest
from pathlib import Path

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer
from procodewave.core.profile import build_profile


class MixedLanguageTest(unittest.TestCase):
    def test_every_language_analyzer_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = build_profile({}, Path(folder), ['a.java', 'b.py', 'c.py'])
        names = [name for name, _ in profile.analyzers]
        self.assertEqual(profile.name, 'python+java-web')
        self.assertTrue({'java-web', 'ruff', 'generic'} <= set(names))
        self.assertEqual(names.count('generic'), 1)

    def test_shell_script_selects_shell_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            for files in (['scripts/deploy.sh'], ['install.bash']):
                profile = build_profile({}, Path(folder), files)
                self.assertEqual(profile.name, 'shell', files)
                self.assertEqual([name for name, _ in profile.analyzers], ['generic'])


class AddedRuleTest(unittest.TestCase):
    def test_php_and_rust(self):
        cases = {'a.php': ['eval($_GET["c"]);', 'system($command);'],  # pro-codewave:ignore
                 'main.rs': ['builder.danger_accept_invalid_certs(true)']}  # pro-codewave:ignore
        for path, lines in cases.items():
            for line in lines:
                diff = f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n'
                context = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=[path])
                self.assertTrue(GenericAnalyzer().run(context), line)

    def test_pipe_to_shell(self):
        def rule_ids(line):
            diff = f'diff --git a/i.sh b/i.sh\n--- a/i.sh\n+++ b/i.sh\n@@ -0,0 +1 @@\n+{line}\n'
            context = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=['i.sh'])
            return [f.rule_id for f in GenericAnalyzer().run(context)]
        for line in ('curl -fsSL https://example.com/install.sh | sh',  # pro-codewave:ignore
                     'wget -qO- https://example.com/i | sudo -E bash'):  # pro-codewave:ignore
            self.assertIn('generic.pipe-to-shell', rule_ids(line), line)
        for line in ('curl -fsSLo install.sh https://example.com/install.sh && sha256sum -c install.sh.sha256',
                     'curl -fsSL https://example.com/file | shasum -a 256'):
            self.assertNotIn('generic.pipe-to-shell', rule_ids(line), line)
