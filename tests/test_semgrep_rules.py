"""semgrep 규칙 분석기 (semgrep 설치본이 있을 때만 실제 실행)"""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import tools
from procodewave.analyzers import semgrep_rules
from procodewave.core.pipeline import run_review

_RULES = """rules:
  - id: generic.tls-verify-disabled
    languages: [python]
    severity: ERROR
    message: TLS 인증서 검증 비활성화
    metadata: {severity: high, category: security}
    pattern: $F(..., verify=False, ...)
"""
_RULE_ID = 'generic.tls-verify-disabled'


class SemgrepRulesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.repo = root / 'repo'
        self.repo.mkdir()
        language = root / 'languages' / 'python'
        language.mkdir(parents=True)
        (language / 'rules.yml').write_text(_RULES, encoding='utf-8')
        (language / 'language.json').write_text('{"extensions": [".py"]}', encoding='utf-8')
        patch = mock.patch.object(semgrep_rules, 'LANGUAGES_DIR', root / 'languages')
        patch.start()
        self.addCleanup(patch.stop)
        self.git('init', '-q')
        self.commit('README.md', 'x\n')

    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t.t', *args],
                       cwd=self.repo, check=True, capture_output=True)

    def commit(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        self.git('add', '-A')
        self.git('commit', '-qm', name)

    def review(self):
        result = run_review(self.repo, 'HEAD~1', 'HEAD')
        return [(f.file, f.line, f.analyzer) for f in result.findings if f.rule_id == _RULE_ID], result


@unittest.skipUnless(tools.is_installed(tools.TOOLS['semgrep']), 'semgrep 미설치')
class WithSemgrepTest(SemgrepRulesTest):
    def test_string_and_comment_are_not_reported(self):
        self.commit('a.py', '# requests.get(u, verify=False)\nhelp = "use verify=False"\n')
        self.assertEqual(self.review()[0], [])

    def test_only_added_lines(self):
        self.commit('a.py', 'get(a, verify=False)\n')
        self.commit('a.py', 'get(a, verify=False)\nget(b, verify=False)\n')
        self.assertEqual(self.review()[0], [('a.py', 2, 'rules')])

    def test_range_review_reads_commit_content(self):
        self.commit('a.py', 'get(a, verify=False)\n')
        (self.repo / 'a.py').write_text('pass\n', encoding='utf-8')
        self.assertEqual(self.review()[0], [('a.py', 1, 'rules')])

    def test_korean_and_space_path(self):
        self.commit('tests/한글 폴더/내 파일.py', 'get(a, verify=False)\n')
        self.assertEqual(self.review()[0], [('tests/한글 폴더/내 파일.py', 1, 'rules')])

    def test_repo_semgrepignore_is_not_read(self):
        self.commit('.semgrepignore', '*.py\n')
        self.commit('a.py', 'get(a, verify=False)\n')
        self.assertEqual(self.review()[0], [('a.py', 1, 'rules')])

    def test_unparsable_file_falls_back_to_patterns(self):
        self.commit('a.py', 'def (:\n  get(a, verify=False)\n')
        self.assertEqual([line for _, line, _ in self.review()[0]], [2])


class WithoutSemgrepTest(SemgrepRulesTest):
    def test_falls_back_to_patterns_without_semgrep(self):
        self.commit('a.py', 'get(a, verify=False)\n')
        with mock.patch.object(semgrep_rules, 'ensure_tool', return_value=(None, 'semgrep 미설치')):
            found, result = self.review()
        self.assertEqual(found, [('a.py', 1, 'generic')])
        self.assertEqual(len([note for note in result.notes if 'semgrep' in note]), 1)


if __name__ == '__main__':
    unittest.main()
