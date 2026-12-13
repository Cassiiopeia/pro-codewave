import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from procodewave.core.report_view import headline

ROOT = Path(__file__).resolve().parent.parent


class BundledWheelsTest(unittest.TestCase):
    def test_imports_without_site_packages(self):
        # -S: 설치된 패키지 없이도 동봉 wheel 로 import
        code = 'import procodewave, sqlparse, bs4; print("ok")'
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run([sys.executable, '-S', '-c', code], cwd=temp, env=env,
                                    capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), 'ok', result.stderr)


class IncompleteVerdictTest(unittest.TestCase):
    def test_clean(self):
        self.assertTrue(headline([], ['안내']).startswith('✅'))

    def test_failed_analyzer_is_not_reported_as_clean(self):
        for note in ('분석기 `java-web` 실패: RuntimeError: x', '분석기 `x` 로드 실패: E'):
            with self.subTest(note=note):
                self.assertTrue(headline([], [note]).startswith('⚠️'))


if __name__ == '__main__':
    unittest.main()
