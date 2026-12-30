"""설정 3계층 (#7), CLI 엔진 (#9)"""
import unittest
from unittest import mock

from procodewave import llm_review

ANSWER = '## 1. 변경 요약 및 영향 범위\n- x\n\n## 2. 사이드이펙트 및 결함 분석\n발견된 결함 없음\n'


class CliEngine(unittest.TestCase):
    def run_engine(self, engine):
        seen = {}

        def runner(args, prompt, cwd):
            seen.update(args=args, prompt=prompt, cwd=cwd)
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
            self.assertEqual('high', seen['args'][seen['args'].index('--effort') + 1])
            self.assertIn('"language": "english"', seen['args'][seen['args'].index('--settings') + 1])
            self.assertIn('diff', seen['prompt'])
        with self.subTest('codex'):
            result, seen = self.run_engine('codex-cli')
            self.assertTrue(result['llm_used'])
            self.assertEqual('read-only', seen['args'][seen['args'].index('--sandbox') + 1])
            self.assertIn('--ignore-user-config', seen['args'])
            self.assertIn('model_reasoning_effort=high', seen['args'])
            for feature in ('shell_tool', 'unified_exec', 'code_mode_host'):
                self.assertIn(feature, seen['args'])


if __name__ == '__main__':
    unittest.main()
