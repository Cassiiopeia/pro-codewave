"""2·3단계 리뷰에서 나온 문제"""
import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import cli, tools
from procodewave.analyzers.java_web import JavaWebAnalyzer, convert_report
from procodewave.core import trust
from procodewave.core.pipeline import run_review
from tests.test_presets import _repo


class GoSafetyTest(unittest.TestCase):
    def scan(self, is_fork):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(trust, 'is_fork_pull_request', return_value=is_fork), \
                mock.patch('procodewave.analyzers.command.run_process') as run, \
                mock.patch('procodewave.analyzers.command.ensure_tool', return_value=(Path('/managed'), '')):
            run.return_value = subprocess.CompletedProcess([], 0, '{"runs": []}', '')
            run_review(_repo(Path(folder), {'a.go': 'package a\n', 'a.py': 'x = 1\n'}), 'HEAD~1')
        return run.call_args_list

    def test_cgo_is_always_off(self):
        gosec = [call for call in self.scan(False) if './...' in call.args[0]]
        # run_process(명령, 폴더, 시간 제한, 환경)
        self.assertEqual(gosec[0].args[3]['CGO_ENABLED'], '0')

    def test_suppression_comments_are_ignored_only_on_fork(self):
        def arguments(is_fork):
            return [part for call in self.scan(is_fork) for part in call.args[0]]
        for flag in ('-nosec', '--ignore-nosec', '--ignore-noqa'):
            self.assertIn(flag, arguments(True))
            self.assertNotIn(flag, arguments(False))


class JavaOptionTest(unittest.TestCase):
    def test_order_by_only_covers_the_sort_position(self):
        def severity(snippet):
            report = {'security_warnings': [{'type': 'SQL_INJECTION_HINT', 'location': 'a.xml:1',
                                             'snippet': snippet, 'message': 'm'}]}
            return convert_report(report, [])[0].severity
        self.assertEqual(severity('ORDER BY id LIMIT ${limit}'), 'high')
        self.assertEqual(severity('(select id from u order by id) and name = ${name}'), 'high')
        self.assertEqual(severity('order by a desc, ${column}'), 'low')

    def test_call_inconsistency_is_opt_in(self):
        report = {'call_inconsistencies': [{'file': 'A.java', 'line': 1, 'core_call': 'a()', 'missing_call': 'b()'}]}
        for options, expected in (({}, 0), ({'call_inconsistency': True}, 1)):
            context = mock.Mock(options=options, cache_dir=Path('/x'), repo_root=Path('/x'), diff_text='',
                                target_label='t', commit_hash=None, extras={})
            with mock.patch('procodewave.analyzers.java_web._refresh_index'), \
                    mock.patch('procodewave.analyzers.java_web.format_markdown_report', return_value=''), \
                    mock.patch('procodewave.analyzers.java_web.analyze_changes', return_value=dict(report)):
                self.assertEqual(len(JavaWebAnalyzer().run(context)), expected)


class GoInstallTest(unittest.TestCase):
    def test_installs_inside_tool_folder(self):
        calls = []

        def runner(command, **kwargs):
            calls.append(kwargs)
            target = tools.executable_path(tools.TOOLS['gosec'], Path(kwargs['cwd']))
            target.parent.mkdir(parents=True)
            target.write_text('')
            return subprocess.CompletedProcess(command, 0, '', '')

        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': home}), \
                mock.patch.object(tools.shutil, 'which', return_value='go'):
            self.assertTrue(tools.ensure_tool('gosec', True, runner)[0])
            self.assertEqual(Path(calls[0]['env']['GOBIN']), tools.tool_dir(tools.TOOLS['gosec']) / 'bin')

    def test_install_all_skips_missing_requirement(self):
        output = io.StringIO()
        with mock.patch.object(tools, 'missing_requirement', return_value='Go 가 필요합니다'), \
                mock.patch.object(tools, 'is_installed', return_value=False), \
                contextlib.redirect_stdout(output):
            self.assertEqual(cli.main(['tools', 'install']), 0)
        self.assertIn('건너뜀', output.getvalue())
