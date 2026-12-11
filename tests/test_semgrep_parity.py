"""semgrep 규칙이 글자 패턴을 대신해도 잡던 줄을 놓치지 않는지, fork PR 에서 숨길 수 없는지"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import tools
from procodewave.core import trust
from procodewave.core.pipeline import run_review
from tests.test_presets import _repo

_EVAL, _SHELL, _TLS = 'generic.dynamic-eval', 'generic.os-command', 'generic.tls-verify-disabled'
_CURL = '"curl -k https://x"'  # pro-codewave:ignore

# 파일 > [(앞뒤 코드 포함 본문, {줄 번호: (rule_id, 심각도)})]
_CASES = {
    'a.php': ('<?php\nexec($cmd);\nexec($cmd, $out);\n\\system($cmd);\n$c = ' + _CURL + ';\n',
              {2: (_EVAL, 'high'), 3: (_EVAL, 'high'), 4: (_SHELL, 'high'), 5: (_TLS, 'high')}),
    'a.rb': ('exec(cmd)\neval(code, binding)\nc = ' + _CURL + '\n',
             {1: (_EVAL, 'high'), 2: (_EVAL, 'high'), 3: (_TLS, 'high')}),
    'A.java': ('class A extends B {\n  void f() {\n    set(ALLOW_ALL_HOSTNAME_VERIFIER);\n'
               '    set(org.apache.http.conn.ssl.SSLConnectionSocketFactory.ALLOW_ALL_HOSTNAME_VERIFIER);\n'
               '    set(new TrustAllCertsManager());\n  }\n  static class TrustAllCerts {}\n'
               '  String c = ' + _CURL + ';\n}\n',
               {3: (_TLS, 'high'), 4: (_TLS, 'high'), 5: (_TLS, 'high'), 7: (_TLS, 'high'), 8: (_TLS, 'high')}),
    'a.go': ('package a\nfunc f(c *C) {\n\t_ = Options{InsecureSkipVerify: true}\n'
             '\tc.InsecureSkipVerify = true\n\t_ = ' + _CURL + '\n}\n',
             {3: (_TLS, 'high'), 4: ('go.tls-skip-verify-assigned', 'low'), 5: (_TLS, 'high')}),
    'a.js': ('eval(code, extra);\nconst c = ' + _CURL + ';\n', {1: (_EVAL, 'high'), 2: (_TLS, 'high')}),
    'b.rb': ('http.verify_mode = OpenSSL::SSL::VERIFY_NONE\n', {1: ('ruby.tls-verify-none', 'low')}),
    'a.cs': ('class A {\n  void F() {\n'
             '    ServicePointManager.ServerCertificateValidationCallback += (a, b, c, d) => true;\n'
             '    ServicePointManager.ServerCertificateValidationCallback = delegate { return true; };\n  }\n}\n',
             {3: (_TLS, 'low'), 4: (_TLS, 'low')}),
    'a.dart': ('void f(HttpClient c) {\n  c.badCertificateCallback = (a, b, d) { return true; };\n}\n',
               {2: (_TLS, 'low')}),
}


@unittest.skipUnless(tools.is_installed(tools.TOOLS['semgrep']), 'semgrep 미설치')
class ParityTest(unittest.TestCase):
    def test_lines_stay_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run_review(_repo(Path(folder), {name: case[0] for name, case in _CASES.items()}), 'HEAD~1')
        for name, (_, expected) in _CASES.items():
            found = {(f.line, f.rule_id, f.severity) for f in result.findings if f.file == name}
            missing = {(line, rule, severity) for line, (rule, severity) in expected.items()} - found
            self.assertEqual(missing, set(), f'{name}: {sorted(found)}')

    def test_mode_comparison_is_not_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            text = 'raise "bad" if http.verify_mode == OpenSSL::SSL::VERIFY_NONE\n'
            result = run_review(_repo(Path(folder), {'a.rb': text}), 'HEAD~1')
        self.assertEqual([f.rule_id for f in result.findings], [])


class ForkSuppressionTest(unittest.TestCase):
    def count(self, is_fork):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(trust, 'is_fork_pull_request', return_value=is_fork):
            text = 'x = "curl -k https://x"  # pro-codewave:ignore\n'
            return len(run_review(_repo(Path(folder), {'a.txt': text}), 'HEAD~1').findings)

    def test_ignore_marker_does_not_hide_findings_on_fork(self):
        self.assertEqual((self.count(False), self.count(True)), (0, 1))
