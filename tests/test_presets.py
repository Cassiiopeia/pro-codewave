"""언어 도구 실행: 관리 설치본, 추가된 줄만, 저장소 설정 차단"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import tools
from procodewave.analyzers.base import find_executable
from procodewave.core import trust
from procodewave.core.languages import DEFAULT_ANALYZERS
from procodewave.core.pipeline import run_review


def _git(folder, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t.t', *args],
                   cwd=folder, check=True, capture_output=True)


def _repo(folder: Path, files: dict, before: dict = None) -> Path:
    _git(folder, 'init', '-q')
    for batch in (before or {'README.md': 'x\n'}, files):
        for name, text in batch.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text, encoding='utf-8')
        _git(folder, 'add', '-A')
        _git(folder, 'commit', '-qm', 'c')
    return folder


class LocalToolTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        binary = self.root / 'node_modules' / '.bin' / 'pcw-fake-tool'
        binary.parent.mkdir(parents=True)
        binary.write_text('#!/bin/sh\n')
        binary.chmod(0o755)

    @unittest.skipIf(os.name == 'nt', 'POSIX 실행 파일')
    def test_repo_binary_is_ignored_by_default(self):
        self.assertIsNone(find_executable('pcw-fake-tool', self.root))
        self.assertTrue(find_executable('pcw-fake-tool', self.root, is_local_allowed=True))

    def test_fork_pull_request_is_untrusted(self):
        event = self.root / 'event.json'
        for head, expected in (('someone/repo', True), ('owner/repo', False)):
            event.write_text(json.dumps({'pull_request': {
                'head': {'repo': {'full_name': head}}, 'base': {'repo': {'full_name': 'owner/repo'}}}}))
            with mock.patch.dict(os.environ, {'GITHUB_EVENT_PATH': str(event)}):
                self.assertIs(trust.is_fork_pull_request(), expected)

    def test_command_analyzer_does_not_run_on_fork(self):
        repo = _repo(self.root, {'.pro-codewave.yml': json.dumps(
            {'analyzers': [{'name': 'command', 'cmd': 'git version'}]}), 'a.txt': 'a\n'})
        with mock.patch.object(trust, 'is_fork_pull_request', return_value=True):
            notes = run_review(repo, 'HEAD~1').notes
        self.assertTrue(any('fork' in note for note in notes), notes)

    def test_clippy_not_in_default_analyzers(self):
        self.assertNotIn('cargo-clippy', DEFAULT_ANALYZERS['rust'])


class ManagedToolTest(unittest.TestCase):
    def review(self, files, before=None):
        with tempfile.TemporaryDirectory() as folder:
            result = run_review(_repo(Path(folder), files, before), 'HEAD~1')
        return result

    @unittest.skipUnless(tools.is_installed(tools.TOOLS['ruff']), 'ruff 미설치')
    def test_only_added_lines_are_reported(self):
        result = self.review({'a.py': 'import os\nimport sys\n'}, {'a.py': 'import os\n'})
        self.assertEqual([(f.rule_id, f.line) for f in result.findings if f.analyzer == 'ruff'], [('F401', 2)])

    @unittest.skipUnless(tools.is_installed(tools.TOOLS['bandit']), 'bandit 미설치')
    def test_same_problem_is_reported_once(self):
        result = self.review({'a.py': 'def run(code):\n    eval(code)\n'})
        self.assertEqual([f.rule_id for f in result.findings if f.line == 2], ['generic.dynamic-eval'])

    @unittest.skipUnless(tools.is_installed(tools.TOOLS['eslint']), 'eslint 미설치')
    def test_eslint_ignores_repo_config(self):
        result = self.review({'eslint.config.js': 'throw new Error("executed");\n',
                              'a.js': '/* eslint-disable react/x */\nconst a = { k: 1, k: 2 };\n'})
        self.assertEqual([(f.rule_id, f.severity) for f in result.findings if f.analyzer == 'eslint'],
                         [('no-dupe-keys', 'low')], result.notes)
