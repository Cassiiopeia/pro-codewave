"""도구 설치기 (설치 명령은 가짜 실행기로 대체)"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import tools


class FakeRunner:
    def __init__(self, returncode=0):
        self.returncode, self.calls = returncode, []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if self.returncode == 0 and '-m' in command and 'venv' in command:
            target = tools.executable_path(tools.TOOLS['ruff'], Path(command[-1]).parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('')
            tools.interpreter_path(Path(command[-1]).parent).write_text('')
        return subprocess.CompletedProcess(command, self.returncode, '', 'boom')


class ToolInstallTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        patch = mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': self.home.name})
        patch.start()
        self.addCleanup(patch.stop)
        # 설치 명령은 가짜 실행기가 받으므로 PC 의 파이썬 버전과 무관하게
        python = mock.patch.object(tools, 'find_tool_python', return_value=sys.executable)
        python.start()
        self.addCleanup(python.stop)

    def test_installs_once_and_keeps_stdout_clean(self):
        runner = FakeRunner()
        path, reason = tools.ensure_tool('ruff', True, runner)
        self.assertTrue(path and not reason, reason)
        self.assertTrue(all(kwargs.get('capture_output') for _, kwargs in runner.calls))
        calls = len(runner.calls)
        self.assertEqual(tools.ensure_tool('ruff', True, runner)[0], path)
        self.assertEqual(len(runner.calls), calls)

    def test_no_install_does_not_run(self):
        runner = FakeRunner()
        path, reason = tools.ensure_tool('ruff', False, runner)
        self.assertIsNone(path)
        self.assertIn('tools install', reason)
        self.assertEqual(runner.calls, [])

    def test_install_failure_returns_reason(self):
        path, reason = tools.ensure_tool('ruff', True, FakeRunner(returncode=1))
        self.assertIsNone(path)
        self.assertIn('boom', reason)

    def test_partial_install_is_reinstalled(self):
        folder = tools.tool_dir(tools.TOOLS['ruff'])
        stale = tools.executable_path(tools.TOOLS['ruff'], folder)
        stale.parent.mkdir(parents=True)
        stale.write_text('')
        runner = FakeRunner()
        self.assertTrue(tools.ensure_tool('ruff', True, runner)[0])
        self.assertTrue(runner.calls)

    def test_old_python_returns_reason(self):
        with mock.patch.object(tools, 'find_tool_python', return_value=None):
            path, reason = tools.ensure_tool('semgrep', True, FakeRunner())
        self.assertIsNone(path)
        self.assertIn('3.10', reason)
