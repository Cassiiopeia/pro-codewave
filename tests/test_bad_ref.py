"""없는 ref 는 빈 결과가 아니라 오류 (#13)"""
import os
import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.cli import main

# CLI 를 부르는 테스트: 분석 도구를 내려받지 않음
os.environ['PROCODEWAVE_AUTO_INSTALL'] = '0'


class BadRef(unittest.TestCase):
    def test_unknown_base_fails_loudly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for args in (['init', '-q'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'init']):
                subprocess.run(['git', '-C', str(root), *args], check=True)
            for command in ('review', 'check'):
                error = io.StringIO()
                with contextlib.redirect_stderr(error), contextlib.redirect_stdout(io.StringIO()):
                    code = main([command, '--repo-path', str(root), '--base', 'HEAD~99'])
                self.assertEqual(2, code, command)
                self.assertIn('HEAD~99', error.getvalue())


if __name__ == '__main__':
    unittest.main()
