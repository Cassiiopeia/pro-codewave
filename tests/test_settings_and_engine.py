"""설정 3계층 (#7), CLI 엔진 (#9)"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import llm_cli, llm_review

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
                script.write_text('import sys\nargs = sys.argv[1:]\n'
                                  'print(open(args[args.index("--settings") + 1], encoding="utf-8").read())\n')
                is_windows = os.name == 'nt'
                fake = Path(folder) / ('claude.cmd' if is_windows else 'claude')
                fake.write_text(f'@"{sys.executable}" "{script}" %*\n' if is_windows
                                else f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
                fake.chmod(0o755)
                with mock.patch('shutil.which', return_value=str(fake)):
                    answer = llm_cli.call_cli('claude-cli', '', 'system', 'user', None)
                self.assertEqual('english', json.loads(answer)['language'])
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
