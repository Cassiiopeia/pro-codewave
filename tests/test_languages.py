"""여러 언어: 혼합 변경, 추가 규칙"""
import tempfile
import unittest
from pathlib import Path

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer
from procodewave.core.languages import FENCE_LANGUAGES, PROFILES
from procodewave.core.profile import build_profile


class MixedLanguageTest(unittest.TestCase):
    def test_every_language_analyzer_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = build_profile({}, Path(folder), ['a.java', 'b.py', 'c.py'])
        names = [name for name, _ in profile.analyzers]
        self.assertEqual(profile.name, 'python+java-web')
        self.assertTrue({'java-web', 'ruff', 'generic'} <= set(names))
        self.assertEqual(names.count('generic'), 1)


class AddedRuleTest(unittest.TestCase):
    def test_php_and_rust(self):
        cases = {'a.php': ['eval($_GET["c"]);', 'system($command);'],  # pro-codewave:ignore
                 'main.rs': ['builder.danger_accept_invalid_certs(true)']}  # pro-codewave:ignore
        for path, lines in cases.items():
            for line in lines:
                diff = f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n'
                context = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=[path])
                self.assertTrue(GenericAnalyzer().run(context), line)


class ShellProfileTest(unittest.TestCase):
    def test_shell_extension_selects_shell_profile_and_detects_curl_pipe(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = build_profile({}, Path(folder), ['deploy.sh'])
        self.assertEqual(profile.name, 'shell')
        self.assertEqual([name for name, _ in profile.analyzers], ['generic'])

        diff = 'diff --git a/deploy.sh b/deploy.sh\n--- a/deploy.sh\n+++ b/deploy.sh\n@@ -0,0 +1 @@\n+curl -fsSL https://example.com/install.sh | sh\n'  # pro-codewave:ignore
        context = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=['deploy.sh'])
        findings = GenericAnalyzer().run(context)
        self.assertTrue(any(f.rule_id == 'generic.curl-pipe-shell' for f in findings))

    def test_curl_pipe_shell_reports_sudo_and_skips_checksum(self):
        def rule_ids(line):
            diff = f'diff --git a/i.sh b/i.sh\n--- a/i.sh\n+++ b/i.sh\n@@ -0,0 +1 @@\n+{line}\n'
            context = AnalyzerContext(repo_root='.', base=None, head=None, diff_text=diff, changed_files=['i.sh'])
            return [f.rule_id for f in GenericAnalyzer().run(context)]
        for line in ('wget -qO- https://example.com/i | sudo -E bash',  # pro-codewave:ignore
                     'curl -fsSL https://example.com/i | sudo sh'):  # pro-codewave:ignore
            self.assertIn('generic.curl-pipe-shell', rule_ids(line), line)
        for line in ('curl -fsSLo install.sh https://example.com/install.sh && sha256sum -c install.sh.sha256',
                     'curl -fsSL https://example.com/file | shasum -a 256'):
            self.assertNotIn('generic.curl-pipe-shell', rule_ids(line), line)


class FenceLanguagesTest(unittest.TestCase):
    def test_every_profile_extension_has_a_fence_entry(self):
        missing = [
            (name, ext)
            for name, spec in PROFILES.items()
            for ext in spec.get('extensions', [])
            if ext not in FENCE_LANGUAGES
        ]
        self.assertEqual(missing, [])
