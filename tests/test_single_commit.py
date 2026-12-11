"""커밋이 1개뿐인 저장소: 기준을 지정하지 않으면 전체 파일이 검토 대상"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.core.pipeline import run_review


class SingleCommitTest(unittest.TestCase):
    def test_all_files_are_reviewed_without_base(self):
        with tempfile.TemporaryDirectory() as folder:
            def git(*args):
                subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t.t', *args],
                               cwd=folder, check=True, capture_output=True)
            git('init', '-q', '-b', 'work')
            Path(folder, 'a.go').write_text('package a\n', encoding='utf-8')
            git('add', '-A')
            git('commit', '-qm', 'one')
            self.assertEqual(run_review(Path(folder), None, 'HEAD').changed_files, ['a.go'])
