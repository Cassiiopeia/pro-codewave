"""generic 분석기 오탐 방지 (#12)"""
import unittest
from pathlib import Path

from procodewave.analyzers.base import AnalyzerContext
from procodewave.analyzers.generic import GenericAnalyzer

ROOT = Path(__file__).resolve().parent.parent


def scan(path, lines):
    diff = f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n'
    diff += ''.join(f'+{line}\n' for line in lines)
    return GenericAnalyzer().run(AnalyzerContext(ROOT, None, None, diff, [path]))


class FalsePositive(unittest.TestCase):
    def test_environment_reference_is_not_secret(self):
        line = 'TWINE_PASSWORD="$PYPI_TOKEN" python -m twine upload dist/*'
        self.assertEqual([], scan('release.yml', [line]))

    def test_ignore_marker_skips_line(self):
        value = 'abcd' + 'efgh1234'
        self.assertEqual([], scan('a.py', [f'password = "{value}"  # pro-codewave:ignore']))
        self.assertEqual(1, len(scan('a.py', [f'password = "{value}"'])))

    def test_rule_suffixes_filter_files(self):
        import re
        from unittest import mock

        suffix_rule = (
            'generic.shell-only',
            'medium',
            'security',
            re.compile(r'rm\s+-rf\s+/'),
            'Dangerous recursive delete',
            0,
            ('.sh',),
        )
        with mock.patch('procodewave.analyzers.generic._RULES', [suffix_rule]):
            sh_findings = scan('deploy.sh', ['rm -rf /tmp/build'])
            py_findings = scan('app.py', ['rm -rf /tmp/build'])
        self.assertEqual(['generic.shell-only'], [f.rule_id for f in sh_findings])
        self.assertEqual([], py_findings)

    def test_todo_security_skips_author_mentions(self):
        self.assertEqual([], scan('app.py', ['# TODO: update author name in the footer', '# TODO: list authors']))  # pro-codewave:ignore
        self.assertEqual(
            ['generic.todo-security', 'generic.todo-security'],
            [f.rule_id for f in scan('app.py', ['# TODO add authentication', '# FIXME auth check'])],  # pro-codewave:ignore
        )

    def test_dynamic_eval_skips_definitions(self):
        self.assertEqual([], scan('app.py', ['    def eval(self, expr):']))  # pro-codewave:ignore
        self.assertEqual([], scan('app.js', ['function exec(cmd) {']))  # pro-codewave:ignore
        self.assertEqual(
            ['generic.dynamic-eval', 'generic.dynamic-eval'],
            [f.rule_id for f in scan('app.py', ['eval(user_input)', 'exec(code)'])],  # pro-codewave:ignore
        )

    def test_os_command_catches_shell_true_after_nested_call(self):
        self.assertEqual([], scan('app.py', ["subprocess.run(['ls'])"]))
        self.assertEqual(
            ['generic.os-command', 'generic.os-command'],
            [
                f.rule_id
                for f in scan('app.py', ['subprocess.run(build_cmd(user), shell=True)', 'subprocess.run(cmd, shell=True)'])  # pro-codewave:ignore
            ],
        )

    def test_tls_verify_disabled_catches_combined_curl_k_flags(self):
        self.assertEqual(
            [],
            scan('fetch.sh', ['curl -fsSL https://internal.example/api', 'curl -o out-k https://internal.example/api']),
        )
        flagged = scan(
            'fetch.sh',
            [
                'curl -sk https://internal.example/api',  # pro-codewave:ignore
                'curl -kL https://internal.example/api',  # pro-codewave:ignore
                'curl -k https://internal.example/api',  # pro-codewave:ignore
            ],
        )
        self.assertEqual(['generic.tls-verify-disabled'] * 3, [f.rule_id for f in flagged])

    def test_own_sources_are_clean(self):
        for path in ('.github/workflows/release.yml', 'procodewave/analyzers/generic.py', 'procodewave/analyzers/generic_rules.json', 'tests/test_core_pipeline.py'):
            lines = (ROOT / path).read_text(encoding='utf-8').splitlines()
            self.assertEqual([], [(f.rule_id, f.line) for f in scan(path, lines)], path)


if __name__ == '__main__':
    unittest.main()
