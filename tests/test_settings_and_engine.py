"""설정 3계층 (#7), CLI 엔진 (#9)"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from procodewave import code_reader, llm_cli, llm_code_reading, llm_read, llm_review, review_session
from procodewave.core import pipeline
from procodewave.core.redact import Redactor
from procodewave.core.settings import load_effective_settings

ANSWER = '## 1. 변경 요약 및 영향 범위\n- x\n\n## 2. 사이드이펙트 및 결함 분석\n발견된 결함 없음\n'


class CliEngine(unittest.TestCase):
    def run_engine(self, engine):
        seen = {}

        def runner(args, prompt, cwd):
            seen.update(args=args, prompt=prompt, cwd=cwd)
            if '--settings' in args:
                seen['settings'] = Path(args[args.index('--settings') + 1]).read_text(encoding='utf-8')
            return ANSWER

        with mock.patch('shutil.which', return_value='/bin/tool'):
            result = llm_review.review_commit('diff', '', {}, engine=engine, cli_runner=runner)
        return result, seen

    def check_code_copy(self):
        """Links, secret files and secret values stay out; reading that fails leaves a review from the diff"""
        token = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'  # built at run time, not a real token
        with tempfile.TemporaryDirectory() as folder:
            repo, outside, copy = Path(folder) / 'repo', Path(folder) / 'outside.txt', Path(folder) / 'copy'
            repo.mkdir()
            outside.write_text('CANARY_OUTSIDE')
            (repo / 'app.py').write_text('token = "' + token + '"\n')
            (repo / '.env').write_text('API_KEY=value-of-the-env-file\n')
            (repo / 'image.bin').write_bytes(b'\0\1\2')
            is_link_made = True
            try:
                (repo / 'link.txt').symlink_to(outside)
            except OSError:  # Windows without the right to make links
                is_link_made = False
            git = ['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.com']
            for args in (['init', '-q'], ['add', '-f', '.'], ['commit', '-qm', 'one']):
                subprocess.run(git + args, check=True)
            for source in ('HEAD', llm_read.STAGED, llm_read.WORKING):
                shutil.rmtree(copy, ignore_errors=True)
                copy.mkdir()
                llm_read.write_copy(repo, source, copy, Redactor())
                self.assertEqual(['app.py'], sorted(p.name for p in copy.rglob('*') if p.is_file()), source)
                self.assertNotIn(token, (copy / 'app.py').read_text())
            self.assertTrue(is_link_made or os.name == 'nt')
            self.check_code_reader(repo, token)
            # the tools are the three readers and no settings file can widen them
            seen = []

            def run(args, **kwargs):
                seen.append(args)
                if '--version' in args:
                    return subprocess.CompletedProcess(args, 0, '2.1.358 (Claude Code)', '')
                lines = [{'type': 'assistant', 'message': {'content': [
                    {'type': 'tool_use', 'id': '1', 'name': 'Read', 'input': {'file_path': 'app.py'}},
                    {'type': 'tool_use', 'id': '2', 'name': 'Read', 'input': {'file_path': str(outside)}}]}},
                    {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': '2', 'is_error': True}]}},
                    {'type': 'result', 'result': ANSWER}]
                return subprocess.CompletedProcess(args, 0, '\n'.join(map(json.dumps, lines)), '')

            with mock.patch('shutil.which', return_value='/bin/claude'), mock.patch.object(llm_read.subprocess, 'run', run):
                self.assertEqual((ANSWER, 1), llm_read.ask_reading('', '', 'question', copy))
            command = seen[-1]
            self.assertEqual('Read,Grep,Glob', command[command.index('--tools') + 1])
            self.assertEqual('', command[command.index('--setting-sources') + 1])
            self.assertEqual('default', command[command.index('--permission-mode') + 1])
            self.assertIn('--safe-mode', command)
        # a login that needs the user's settings: the reason is readable and carries no path or token
        stopped = {'type': 'result', 'is_error': True, 'result': 'Invalid key in /home/someone/.claude/settings.json ' + token}

        def fail(args, **kwargs):
            is_version = '--version' in args
            return subprocess.CompletedProcess(args, 0 if is_version else 1,
                                               '2.1.358 (Claude Code)' if is_version else json.dumps(stopped), '')

        with mock.patch('shutil.which', return_value='/bin/claude'), mock.patch.object(llm_read.subprocess, 'run', fail), \
                tempfile.TemporaryDirectory() as folder, self.assertRaises(llm_read.ReadingUnavailable) as raised:
            llm_read.ask_reading('', '', 'question', Path(folder))
        self.assertIn('login that needs your settings', str(raised.exception))
        self.assertNotIn(token, str(raised.exception))
        self.assertNotIn('someone', str(raised.exception))
        # a repository cannot turn reading on, not even when its config is trusted
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': folder}):
            repo = Path(folder) / 'repo'
            repo.mkdir()
            (repo / '.pro-codewave.json').write_text(json.dumps(
                {'llm': {'read_code': True}, 'paths': {'src': {'llm': {'read_code': True}}}}))
            for is_trusted in (False, True):
                data = load_effective_settings(repo, None, is_trusted)[0]
                self.assertNotIn('read_code', data.get('llm') or {}, is_trusted)
                self.assertNotIn('read_code', str(data.get('paths')), is_trusted)
        self.check_reading_by_request()
        # reading fails > the review without tools still runs and says why
        with mock.patch('shutil.which', return_value='/bin/tool'), \
                mock.patch.object(llm_code_reading, 'ask_reading', side_effect=llm_read.ReadingUnavailable('usage limit')):
            result = llm_review.review_commit('diff', '', {}, engine='claude-cli', cli_runner=lambda *a: ANSWER,
                                              code_copy=lambda folder, redactor: None)
        self.assertTrue(result['llm_used'])
        self.assertIn('code not read directly: usage limit', result['markdown'])

    def check_reading_by_request(self):
        """Engines without file tools ask in text; the action input turns reading on over the user setting"""
        replies = ['READ app.py', ANSWER]
        with mock.patch('shutil.which', return_value='/bin/tool'):
            result = llm_review.review_commit(
                'diff', '', {}, engine='codex-cli', cli_runner=lambda *a: replies.pop(0),
                code_reader=lambda redactor: SimpleNamespace(answer=lambda wanted: 'x', is_full=False, read_paths={'app.py'}),
                code_copy=lambda folder, redactor: self.fail('copied'))
        self.assertIn('code read by request: 1 files', result['markdown'])
        for written, setting, is_reading in (('true', False, True), ('false', True, False), ('', True, True)):
            seen = []
            with mock.patch.dict(os.environ, {'PROCODEWAVE_READ_CODE': written}), mock.patch.object(
                    llm_review, 'review_commit', lambda *a, **kwargs: seen.append(kwargs) or {'llm_used': True}):
                pipeline._add_llm_review(Path.cwd(), 'HEAD', '', [], {'repo': 'r'},
                                         {'engine': 'codex-cli', 'read_code': setting}, [], lambda: '', 'HEAD')
            self.assertEqual(is_reading, seen[0]['code_reader'] is not None, (written, setting))

    def check_code_reader(self, repo, token):
        """Requests in text: only reviewed files, masked, capped; the rounds end with a review"""
        reader = code_reader.CodeReader(repo, 'HEAD', Redactor())
        requests, unknown = code_reader.parse_requests(
            'READ app.py 1-5\nREAD ../outside.txt\nREAD /etc/passwd\nREAD .env\nREAD link.txt\nFIND CANARY\n'
            'FIND token\nLIST .\nplease show me everything')
        self.assertEqual(['please show me everything'], unknown)
        answer = reader.answer(requests)
        for hidden in (token, 'CANARY_OUTSIDE', 'value-of-the-env-file', 'root:'):
            self.assertNotIn(hidden, answer)
        self.assertEqual({'app.py'}, reader.read_paths)
        self.assertEqual(4, answer.count('no such file'))
        self.assertIn('FIND CANARY:\nno match', answer)
        # shapes weak models use, a range outside the file, a huge number and a long line
        (repo / 'long.py').write_text('x = "' + 'a' * 400 + '"\n')
        shapes = code_reader.CodeReader(repo, llm_read.WORKING, Redactor())
        for written in ('app.py:1-5', 'app.py:1', './app.py', '.\\app.py'):
            self.assertIn('READ app.py 1-1:', shapes.answer([code_reader.Request('READ', written)]), written)
        for written in ('app.py 9', 'app.py 5-2'):
            self.assertIn('has 1 lines', shapes.answer([code_reader.Request('READ', written)]), written)
        self.assertIn('no such file', shapes.answer([code_reader.Request('READ', 'app.py ' + '9' * 5000)]))
        self.assertIn('line cut', shapes.answer([code_reader.Request('READ', 'long.py')]))
        self.assertIn('line cut', shapes.answer([code_reader.Request('FIND', 'aaa')]))
        self.assertNotIn('\\', review_session.READING)
        many = reader.answer([code_reader.Request('FIND', 'to')] * 40)
        self.assertIn('over the limit', many)
        review = '## 1. x\n## 2. y\n'
        for replies, rounds in ((['READ app.py', 'DONE', review], 3), (['what?', review], 2),
                                (['FIND token'] * 3 + [review], 4)):
            sent = []
            outcome = review_session.review_with_reading(
                lambda messages: sent.append(messages) or SimpleNamespace(text=replies[len(sent) - 1], usage={}),
                'system', 'user', code_reader.CodeReader(repo, 'HEAD', Redactor()),
                lambda text: text.startswith('## 1.'), 3)
            self.assertEqual((review, rounds), (outcome.text, outcome.rounds))
            self.assertEqual(sent[0], sent[-1][:2])  # the earlier messages never change
        with self.assertRaises(review_session.NoReview):
            review_session.review_with_reading(lambda messages: SimpleNamespace(text='hm', usage={}), 'system', 'user',
                                               reader, lambda text: False, 3)

    def test_cli_engines_have_no_tools(self):
        with self.subTest('claude'):
            result, seen = self.run_engine('claude-cli')
            self.assertTrue(result['llm_used'])
            self.assertIn('--tools=', seen['args'])
            self.assertNotIn('--allowedTools', seen['args'])
            self.assertEqual('user', seen['args'][seen['args'].index('--setting-sources') + 1])
            self.assertIn('--safe-mode', seen['args'])
            # the reviewer's own model, effort and language do not reach the review (#190)
            self.assertEqual('claude-sonnet-5-6', seen['args'][seen['args'].index('--model') + 1])
            self.assertEqual('xhigh', seen['args'][seen['args'].index('--effort') + 1])
            self.assertIn('"language": "english"', seen['settings'])
            self.assertIn('model: claude-sonnet-5-6, effort: xhigh', result['markdown'])
            with mock.patch.dict(os.environ, {'CLAUDE_CODE_USE_BEDROCK': '1'}):
                self.assertNotIn('--model', self.run_engine('claude-cli')[1]['args'])
        with self.subTest('arguments reach a real process'):
            # on Windows the installed claude is a .cmd file: what it is given must arrive whole
            with tempfile.TemporaryDirectory() as folder:
                script = Path(folder) / 'fake.py'
                script.write_text(
                    'import json, sys\nargs = sys.argv[1:]\n'
                    'if "--version" in args:\n    print("2.1.358 (Claude Code)")\n'
                    'elif "stream-json" in args:\n    print(json.dumps({"type": "result", "result": json.dumps(args)}))\n'
                    'else:\n    print(open(args[args.index("--settings") + 1], encoding="utf-8").read())\n')
                is_windows = os.name == 'nt'
                fake = Path(folder) / ('claude.cmd' if is_windows else 'claude')
                fake.write_text(f'@"{sys.executable}" "{script}" %*\n' if is_windows
                                else f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
                fake.chmod(0o755)
                with mock.patch('shutil.which', return_value=str(fake)):
                    answer = llm_cli.call_cli('claude-cli', '', 'system', 'user', None)
                self.assertEqual('english', json.loads(answer)['language'])
                with mock.patch('shutil.which', return_value=str(fake)):
                    received = json.loads(llm_read.ask_reading('', '', 'user', Path(folder))[0])
                # the empty value and the comma list are what keeps the reading inside the copy
                self.assertEqual('', received[received.index('--setting-sources') + 1])
                self.assertEqual('Read,Grep,Glob', received[received.index('--tools') + 1])
        with self.subTest('the copy claude may read'):
            self.check_code_copy()
            self.assertIn('diff', seen['prompt'])
        with self.subTest('codex'):
            result, seen = self.run_engine('codex-cli')
            self.assertTrue(result['llm_used'])
            self.assertEqual('read-only', seen['args'][seen['args'].index('--sandbox') + 1])
            self.assertIn('--ignore-user-config', seen['args'])
            self.assertIn('model_reasoning_effort=xhigh', seen['args'])
        with self.subTest('codex model without xhigh'):
            tried = []

            def runner(args, prompt, cwd):
                tried.append(args)
                if 'model_reasoning_effort=xhigh' in args:
                    raise llm_cli.CliFailure(1, 'ERROR: unsupported reasoning effort xhigh')
                return ANSWER

            with mock.patch('shutil.which', return_value='/bin/tool'):
                result = llm_review.review_commit('diff', '', {}, engine='codex-cli', model='old', cli_runner=runner)
            # the second try answered: the report says what it used and the review did not fail
            self.assertTrue(result['llm_used'])
            self.assertIn('effort: high', result['markdown'])
            self.assertIn('model_reasoning_effort=high', tried[-1])
            for feature in ('shell_tool', 'unified_exec', 'code_mode_host'):
                self.assertIn(feature, seen['args'])


if __name__ == '__main__':
    unittest.main()
