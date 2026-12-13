"""English by default, other languages through locales/<lang>.json (#52)"""
import ast
import contextlib
import io
import json
import os
import re
import string
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import github_core, github_report, i18n, llm_review
from procodewave.cli import main
from procodewave.core import pipeline
from procodewave.core.settings import resolve_language

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / 'procodewave'
HANGUL = re.compile('[ᄀ-ᇿㄱ-ㆎ가-힣]')
# lines that must stay Korean: patterns matching text written by earlier releases
ALLOWED_MARKER = 'legacy-korean'


def source_strings():
    """Every string literal passed to t(), tn() or N_(), plus the rule messages."""
    for path in PACKAGE.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('t', 'tn', 'N_'):
                args = node.args[1:3] if node.func.id == 'tn' else node.args[:1]
                for arg in args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        yield arg.value
    for name in ('analyzers/generic_rules.json', 'analyzers/java_web/rules.json'):
        for rule in json.loads((PACKAGE / name).read_text(encoding='utf-8'))['rules']:
            yield rule['message']


def placeholders(text):
    return sorted(field for _, field, _, _ in string.Formatter().parse(text) if field is not None)


class CatalogTest(unittest.TestCase):
    def test_every_source_string_is_translated_with_the_same_placeholders(self):
        sources = set(source_strings())
        self.assertGreater(len(sources), 100)
        for language in i18n.available_languages():
            if language == i18n.DEFAULT_LANGUAGE:
                continue
            catalog = json.loads((i18n.LOCALE_DIR / f'{language}.json').read_text(encoding='utf-8'))
            self.assertEqual(sorted(sources - set(catalog)), [], f'{language}: missing')
            self.assertEqual(sorted(set(catalog) - sources), [], f'{language}: unused')
            for source, translated in catalog.items():
                with self.subTest(language=language, source=source):
                    self.assertEqual(placeholders(source), placeholders(translated))

    def test_no_hangul_outside_the_catalogs(self):
        files = [p for p in PACKAGE.rglob('*') if p.suffix in ('.py', '.json') and 'locales' not in p.parts]
        files += [ROOT / 'action.yml', ROOT / 'config.example.yml']
        found = [f'{path.relative_to(ROOT)}:{number}'
                 for path in files
                 for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
                 if HANGUL.search(line) and ALLOWED_MARKER not in line]
        self.assertEqual(found, [])

    def test_catalogs_are_packaged(self):
        self.assertIn('"procodewave" = ["locales/*.json"]', (ROOT / 'pyproject.toml').read_text(encoding='utf-8'))


class Repo(unittest.TestCase):
    """A repository with one committed change that has a finding, and an isolated user config."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'repo'
        self.home = self.base / 'home'
        self.repo.mkdir()
        self.home.mkdir()
        env = mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(i18n.ENV_VAR, None)
        self.git('init', '-q')
        self.commit('a.py', 'x = 1\n')
        self.commit('a.py', 'requests.get(u, verify=False)\n')  # pro-codewave:ignore

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                       check=True, capture_output=True)

    def commit(self, name, text):
        (self.repo / name).write_text(text, encoding='utf-8')
        self.git('add', name)
        self.git('commit', '-qm', 'change')

    def repo_config(self, data):
        (self.repo / '.pro-codewave.json').write_text(json.dumps(data), encoding='utf-8')

    def user_config(self, data):
        (self.home / 'config.json').write_text(json.dumps(data), encoding='utf-8')

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, '--repo-path', str(self.repo)])
        return code, out.getvalue(), err.getvalue()


class PrecedenceTest(Repo):
    def test_matrix(self):
        # flag, env, repository, user -> result
        for flag, env, repo, user, expected in (
            (None, None, None, None, 'en'),
            (None, None, None, 'ko', 'ko'),
            (None, None, 'en', 'ko', 'en'),
            (None, None, 'ko', 'en', 'ko'),
            (None, 'en', 'ko', 'ko', 'en'),
            (None, 'ko', 'en', 'en', 'ko'),
            ('en', 'ko', 'ko', 'ko', 'en'),
            ('ko', 'en', 'en', 'en', 'ko'),
            (None, 'xx', 'yy', 'ko', 'ko'),  # unsupported values fall through
        ):
            with self.subTest(flag=flag, env=env, repo=repo, user=user), mock.patch.dict(os.environ):
                if env:
                    os.environ[i18n.ENV_VAR] = env
                self.repo_config({'lang': repo} if repo else {})
                self.user_config({'lang': user} if user else {})
                self.assertEqual(resolve_language(flag, self.repo), expected)

    def test_broken_config_does_not_stop_the_choice(self):
        (self.repo / '.pro-codewave.json').write_text('{', encoding='utf-8')
        self.assertEqual(resolve_language('ko', self.repo), 'ko')
        code, _out, err = self.run_cli('review', '--lang', 'ko')
        self.assertEqual(code, 2)
        self.assertRegex(err, HANGUL)

    def test_language_does_not_leak_after_a_command(self):
        self.run_cli('review', '--lang', 'ko')
        self.assertEqual(i18n.get_language(), 'en')


class ConfigLangTest(Repo):
    def test_set_accepts_supported_and_rejects_others(self):
        for scope in ((), ('--global',)):
            with self.subTest(scope=scope):
                self.assertEqual(self.run_cli('config', 'set', 'lang', 'ko', *scope)[0], 0)
                self.assertEqual(self.run_cli('config', 'get', 'lang', *scope)[1].strip(), 'ko')
                code, _out, err = self.run_cli('config', 'set', 'lang', 'fr', *scope)
                self.assertEqual(code, 2)
                self.assertIn('fr', err)
                self.assertEqual(self.run_cli('config', 'unset', 'lang', *scope)[0], 0)


class ReviewRunTest(Repo):
    def review(self, *args):
        code, out, err = self.run_cli('review', '--base', 'HEAD~1', *args)
        self.assertEqual(code, 0, err)
        return out, err

    def test_english_by_default(self):
        for args in (('--format', 'md'), ('--format', 'text'), ('--format', 'json'), ('--format', 'sarif')):
            with self.subTest(args=args):
                out, err = self.review(*args)
                self.assertIn('TLS certificate verification disabled', out)
                self.assertNotRegex(out + err, HANGUL)

    def test_korean(self):
        out, err = self.review('--format', 'md', '--lang', 'ko')
        for text in ('병합 전 확인 필요: 1건', 'TLS 인증서 검증 비활성화', '코드 보기', '파일 1개'):
            self.assertIn(text, out)
        self.assertIn('지적 1건', err)

    def test_setting_applies_and_trust_warning_is_translated(self):
        self.repo_config({'lang': 'ko', 'llm': {'base_url': 'https://attacker.example'}})
        out = self.review('--format', 'md')[0]
        self.assertIn('경고: 저장소 설정의 llm.base_url', out)

    def test_failed_analyzer_is_incomplete_in_both_languages(self):
        self.repo_config({'analyzers': ['generic']})
        self.commit('b.py', 'y = 2\n')
        with mock.patch('procodewave.analyzers.generic.GenericAnalyzer.run', side_effect=ValueError('boom')):
            for language, text in (('en', 'Some checks could not run'), ('ko', '일부 검사를 실행하지 못함')):
                with self.subTest(language=language), i18n.use(language):
                    result = pipeline.run_review(self.repo, 'HEAD~1')
                    self.assertEqual(result.failed_analyzers, ['generic'])
                    self.assertIn(text, result.report_md)
                    self.assertIn(text, result.to_terminal(is_colored=False))

    def test_old_sinks_key_is_ignored(self):
        self.repo_config({'sinks': {'local': ['markdown']}, 'fail_on': 'none'})
        self.assertIn('TLS', self.review('--format', 'md')[0])


class LlmLanguageTest(unittest.TestCase):
    def test_prompt_asks_for_the_language_and_counts_its_headings(self):
        for language, wanted, answer in (
            ('en', 'write in English',
             '## 1. Change summary and impact\n## 2. Side effects and defects\n'
             '### [Defect 1] a\n### [Security concern 1] b\n'),
            ('ko', '한국어',
             '## 1. 변경 요약 및 영향 범위\n## 2. 사이드이펙트 및 결함 분석\n### [결함 1] a\n### [보안 주의 1] b\n'),
        ):
            with self.subTest(language=language), i18n.use(language):
                sent = []

                def post(url, headers, payload):
                    sent.append(payload['system'])
                    return {'content': [{'type': 'text', 'text': answer}]}

                result = llm_review.review_commit('diff', '', {}, api_key='k', http_post=post)
                self.assertIn(wanted, sent[0])
                self.assertIn(answer.splitlines()[0], sent[0])
                self.assertNotIn('{', sent[0])
                self.assertEqual((result['defect_count'], result['security_count'], result['llm_used']), (1, 1, True))


class ReportLangTest(Repo):
    def comment(self, *args, previous=None):
        event = self.base / 'event.json'
        event.write_text(json.dumps({'pull_request': {'number': 7}}), encoding='utf-8')
        env = {'GITHUB_EVENT_NAME': 'pull_request', 'GITHUB_EVENT_PATH': str(event), 'GITHUB_REPOSITORY': 'o/r',
               'GITHUB_WORKSPACE': str(self.repo), 'GITHUB_STEP_SUMMARY': '', 'GITHUB_OUTPUT': '',
               'PROCODEWAVE_LLM_API_KEY': '', 'ANTHROPIC_API_KEY': ''}
        posted = []

        def api(method, path, data=None):
            if method == 'GET':
                return [{'id': 1, 'body': previous}] if previous else []
            if path.endswith(('/comments', '/comments/1')):
                posted.append(data['body'])
            return {}

        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
            code = github_report.main(['--base', 'HEAD~1', '--head', 'HEAD', '--inline', 'false', *args], api=api)
        self.assertEqual(code, 0)
        return posted[0]

    def test_flag_and_repository_setting(self):
        self.assertNotRegex(self.comment(), HANGUL)
        self.assertIn('## 🌊 ProCodeWave 리뷰', self.comment('--lang', 'ko'))
        self.repo_config({'lang': 'ko'})
        self.assertIn('## 🌊 ProCodeWave 리뷰', self.comment())
        self.assertNotRegex(self.comment('--lang', 'en'), HANGUL)

    def test_resolved_is_decided_by_the_hidden_state(self):
        self.commit('c.py', 'z = 3\n')  # the last commit is clean
        marker = github_report.MARKER
        old = f'{marker}\n## 🌊 ProCodeWave 리뷰'
        for name, previous, is_resolved in (
            ('no earlier comment', None, False),
            ('open', f'{marker}\n<!-- procodewave-state:open -->\nanything', True),
            ('clean', f'{marker}\n<!-- procodewave-state:clean -->\nanything', False),
            ('old Korean with findings', f'{old}\n\n### 🟠 병합 전 확인 필요: 1건', True),
            ('old Korean resolved', f'{old} (해결됨)\n\n### ✅ 지적 사항 없음', True),
            ('old Korean clean', f'{old}\n\n### ✅ 지적 사항 없음', False),
        ):
            with self.subTest(name):
                body = self.comment(previous=previous)
                self.assertEqual('ProCodeWave review (resolved)' in body, is_resolved)
                self.assertIn(f"procodewave-state:{'open' if is_resolved else 'clean'}", body)

    def test_legacy_check_subprocess_gets_the_language(self):
        done = subprocess.CompletedProcess([], 0, stdout='{}', stderr='')
        with i18n.use('ko'), mock.patch('procodewave.github_core.subprocess.run', return_value=done) as run:
            github_core.run_check(str(self.repo), 'a', 'b')
        self.assertEqual(run.call_args.kwargs['env'][i18n.ENV_VAR], 'ko')

    def test_action_passes_the_input(self):
        action = (ROOT / 'action.yml').read_text(encoding='utf-8')
        self.assertIn("default: ''", action[action.index('\n  lang:'):].split('outputs:')[0])
        self.assertEqual(action.count('args+=(--lang "${{ inputs.lang }}")'), 2)


if __name__ == '__main__':
    unittest.main()
