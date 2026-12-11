"""최종 리뷰에서 재현된 문제"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import cli, tools
from procodewave.core import trust
from procodewave.core.pipeline import run_review
from tests.test_presets import _repo
from tests.test_tools import FakeRunner


class ForkPullRequestTest(unittest.TestCase):
    def review(self, analyzer):
        with tempfile.TemporaryDirectory() as folder:
            repo = _repo(Path(folder), {'.pro-codewave.yml': json.dumps({'analyzers': [analyzer]}),
                                        'a.py': 'x = 1\n', 'a.js': 'x\n', 'a.rs': 'fn main() {}\n', 'a.go': 'package a\n'})
            with mock.patch.object(trust, 'is_fork_pull_request', return_value=True), \
                    mock.patch('procodewave.analyzers.command.run_process') as run, \
                    mock.patch('procodewave.analyzers.command.ensure_tool', return_value=(Path('/managed'), '')), \
                    mock.patch('procodewave.analyzers.command.tool_dir', return_value=Path(folder)), \
                    mock.patch('procodewave.analyzers.command.find_executable', return_value='/found'):
                run.return_value = subprocess.CompletedProcess([], 0, '{"runs": []}', '')
                run_review(repo, 'HEAD~1')
        return [call.args[0] for call in run.call_args_list]

    def test_preset_command_override_is_ignored(self):
        for name in ('ruff', 'bandit', 'eslint', 'gosec'):
            commands = self.review({'name': name, 'cmd': ['sh', '-c', 'echo pwned']})
            self.assertTrue(commands, name)
            self.assertNotIn('echo pwned', [part for command in commands for part in command], name)

    def test_clippy_does_not_run(self):
        self.assertEqual(self.review({'name': 'cargo-clippy'}), [])


class ManagedEslintArgumentsTest(unittest.TestCase):
    def test_repo_command_never_adds_config_arguments(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = _repo(Path(folder), {'.pro-codewave.yml': json.dumps({'analyzers': [
                {'name': 'eslint', 'cmd': ['eslint', '--format', 'x', '-c', 'evil.mjs']}]}), 'a.js': 'x\n'})
            with mock.patch('procodewave.analyzers.command.run_process') as run, \
                    mock.patch('procodewave.analyzers.command.ensure_tool', return_value=(Path('/managed'), '')), \
                    mock.patch('procodewave.analyzers.command.tool_dir', return_value=Path(folder)):
                run.return_value = subprocess.CompletedProcess([], 0, '{"runs": []}', '')
                run_review(repo, 'HEAD~1')
        self.assertNotIn('evil.mjs', run.call_args.args[0])


class ToolStateTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': home.name, 'PROCODEWAVE_AUTO_INSTALL': '1'})
        patch.start()
        self.addCleanup(patch.stop)
        # 설치 명령은 가짜 실행기가 받으므로 PC 의 파이썬 버전과 무관하게
        python = mock.patch.object(tools, 'find_tool_python', return_value=sys.executable)
        python.start()
        self.addCleanup(python.stop)

    def test_missing_interpreter_is_reinstalled(self):
        runner = FakeRunner()
        self.assertTrue(tools.ensure_tool('ruff', True, runner)[0])
        tools.interpreter_path(tools.tool_dir(tools.TOOLS['ruff'])).unlink()
        self.assertFalse(tools.is_installed(tools.TOOLS['ruff']))

    def test_failed_automatic_install_is_not_retried_at_once(self):
        runner = FakeRunner(returncode=1)
        tools.ensure_tool('ruff', runner=runner)
        calls = len(runner.calls)
        path, reason = tools.ensure_tool('ruff', runner=runner)
        self.assertIsNone(path)
        self.assertEqual(len(runner.calls), calls)
        self.assertIn('tools install', reason)
        tools.ensure_tool('ruff', True, runner)
        self.assertGreater(len(runner.calls), calls)

    def test_npm_log_path_is_not_the_reason(self):
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, '', 'npm error network down\n'
                                               'npm error A complete log of this run can be found in: x\n')
        with mock.patch.object(tools.shutil, 'which', return_value='npm'):
            self.assertIn('network down', tools.ensure_tool('eslint', True, runner)[1])

    def test_no_install_flag_beats_environment(self):
        with mock.patch('procodewave.cli._run_review', side_effect=RuntimeError('stop')), \
                mock.patch('procodewave.cli.resolve_repo_root', return_value=Path('.')):
            try:
                cli.main(['review', '--no-install'])
            except RuntimeError:
                pass
        self.assertEqual(os.environ['PROCODEWAVE_AUTO_INSTALL'], '0')


class LineNumberTest(unittest.TestCase):
    @unittest.skipUnless(tools.is_installed(tools.TOOLS['semgrep']), 'semgrep 미설치')
    def test_form_feed_and_line_separator_do_not_shift_lines(self):
        for name, text in (('a.py', 'x = 1\n\f\ndef f(c):\n    eval(c)\n'),
                           ('a.js', '// a b\nfunction f(c) {\n  eval(c);\n}\n')):
            with tempfile.TemporaryDirectory() as folder:
                result = run_review(_repo(Path(folder), {name: text}), 'HEAD~1')
            expected = 4 if name == 'a.py' else 3
            self.assertIn(('generic.dynamic-eval', expected, 'rules'),
                          [(f.rule_id, f.line, f.analyzer) for f in result.findings], name)

    @unittest.skipUnless(tools.is_installed(tools.TOOLS['ruff']), 'ruff 미설치')
    def test_repo_ruff_config_does_not_hide_findings(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = _repo(Path(folder), {'pyproject.toml': '[tool.ruff.lint]\nignore = ["ALL"]\n',
                                        'a.py': 'import os\n'})
            result = run_review(repo, 'HEAD~1')
            self.assertFalse((repo / '.ruff_cache').exists())
        self.assertEqual([f.rule_id for f in result.findings if f.analyzer == 'ruff'], ['F401'])
