"""git add 전의 새 파일 검사"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.git_ops import get_diff_text


class UntrackedFileTest(unittest.TestCase):
    def test_every_text_file_is_included_and_binary_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            for name in ('app.py', 'web.ts', 'main.go', '.env'):
                (root / name).write_text('value = 1\n', encoding='utf-8')
            (root / 'image.bin').write_bytes(b'\x00\x01\x02')
            diff = get_diff_text(root, 'pre-commit')
        for name in ('app.py', 'web.ts', 'main.go', '.env'):
            self.assertIn(f'+++ b/{name}', diff)
        self.assertNotIn('image.bin', diff)
