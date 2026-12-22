"""설정 3계층 (#7), CLI 엔진 (#9)"""
import unittest
from unittest import mock

from procodewave import llm_review

ANSWER = '## 1. 변경 요약 및 영향 범위\n- x\n\n## 2. 사이드이펙트 및 결함 분석\n발견된 결함 없음\n'


class CliEngine(unittest.TestCase):
    def run_engine(self, engine):
        seen = {}

        def runner(args, prompt, cwd):
            seen.update(args=args, prompt=prompt)
            return ANSWER

        with mock.patch('shutil.which', return_value='/bin/tool'):
            result = llm_review.review_commit('diff', '', {}, engine=engine, cli_runner=runner)
        return result, seen

    def test_claude_is_read_only(self):
        result, seen = self.run_engine('claude-cli')
        self.assertTrue(result['llm_used'])
        self.assertEqual('Read,Grep,Glob', seen['args'][seen['args'].index('--tools') + 1])
        self.assertIn('--safe-mode', seen['args'])
        self.assertIn('diff', seen['prompt'])

    def test_codex_uses_read_only_sandbox(self):
        result, seen = self.run_engine('codex-cli')
        self.assertTrue(result['llm_used'])
        self.assertEqual('read-only', seen['args'][seen['args'].index('--sandbox') + 1])


if __name__ == '__main__':
    unittest.main()
