import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import config_store
from procodewave.cli import main
from procodewave.core import trust
from procodewave.core.profile import ProfileError

try:
    import yaml
except ImportError:
    yaml = None

# 키마다 (허용 입력 -> 저장 값), 거부 입력
CASES = {
    'fail_on': ([('none', 'none'), ('HIGH', 'high'), ('findings', 'findings')], ['', 'severe']),
    'base': ([('origin/develop', 'origin/develop')], ['', '  ', 'a\nb']),
    'profile': ([('auto', 'auto'), ('java-web', 'java-web')], ['cobol', '']),
    'analyzers': ([('generic', ['generic']), ('generic, ruff,generic', ['generic', 'ruff'])], ['', ',', 'generic,nope']),
    'exclude': ([('a/**', ['a/**']), ('**/*.min.js,dist/**', ['**/*.min.js', 'dist/**'])], ['', ' , ']),
    'llm.engine': ([('api', 'api'), ('claude-cli', 'claude-cli'), ('codex-cli', 'codex-cli')], ['gpt']),
    'llm.provider': ([('anthropic', 'anthropic'), ('openai', 'openai'), ('none', 'none')], ['google']),
    'llm.model': ([('some-model', 'some-model')], ['']),
    'llm.base_url': ([('http://localhost:8000/v1', 'http://localhost:8000/v1')], ['localhost', 'file:///x', 'http://a b']),
    'llm.api_key_env': ([('MY_KEY_2', 'MY_KEY_2')], ['sk-abc123', 'lower_case', '']),
    'llm.max_diff_chars': ([('1', 1), ('50000', 50000)], ['0', '-1', '1.5', 'many']),
    'lang': ([('en', 'en'), ('KO', 'ko')], ['fr', '', 'ko_KR']),
}


class KeyValidationTest(unittest.TestCase):
    def test_every_key_has_cases(self):
        self.assertEqual(sorted(CASES), sorted(config_store.KEYS))

    def test_accepts_and_rejects(self):
        for name, (accepted, rejected) in CASES.items():
            for text, value in accepted:
                with self.subTest(key=name, value=text):
                    self.assertEqual(config_store.spec(name).parse(text), value)
            for text in rejected:
                with self.subTest(key=name, rejected=text):
                    with self.assertRaises(ProfileError):
                        config_store.spec(name).parse(text)

    def test_unknown_key(self):
        with self.assertRaises(ProfileError):
            config_store.spec('llm.api_key')


class ConfigCommandBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'repo'
        self.home = Path(temp.name) / 'home'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        env = mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def config(self, *args):
        return self.run_cli('config', *args, '--repo-path', str(self.repo))

    def value_of(self, key, *extra):
        code, out, _err = self.config('get', key, *extra)
        self.assertEqual(code, 0)
        return out.strip()


class SetGetUnsetTest(ConfigCommandBase):
    def round_trip(self, *scope):
        for name, (accepted, _rejected) in CASES.items():
            text, value = accepted[-1]
            if not scope and trust.is_user_only(name, value):
                continue
            default = config_store.KEYS[name].default
            with self.subTest(key=name, scope=scope):
                self.assertEqual(self.config('set', name, text, *scope)[0], 0)
                expected = value if isinstance(value, str) else json.dumps(value)
                self.assertEqual(self.value_of(name, *scope), expected)
                self.assertEqual(self.config('unset', name, *scope)[0], 0)
                expected = default if isinstance(default, str) else json.dumps(default)
                self.assertEqual(self.value_of(name, *scope), expected)

    def test_repository_scope(self):
        self.round_trip()

    def test_global_scope(self):
        self.round_trip('--global')
        self.assertFalse(list(self.repo.glob('.pro-codewave.*')))

    def test_user_only_keys_need_global(self):
        for name, (accepted, _rejected) in CASES.items():
            for text, value in accepted:
                if not trust.is_user_only(name, value):
                    continue
                with self.subTest(key=name, value=text):
                    code, _out, err = self.config('set', name, text)
                    self.assertEqual(code, 2)
                    self.assertIn('--global', err)
                    self.assertFalse(list(self.repo.glob('.pro-codewave.*')))

    def test_project_overrides_global(self):
        self.config('set', 'fail_on', 'low', '--global')
        self.assertEqual(self.value_of('fail_on'), 'low')
        self.config('set', 'fail_on', 'high')
        self.assertEqual(self.value_of('fail_on'), 'high')
        self.assertEqual(self.value_of('fail_on', '--global'), 'low')

    def test_invalid_value_writes_nothing(self):
        code, _out, err = self.config('set', 'fail_on', 'severe')
        self.assertEqual(code, 2)
        self.assertIn('severe', err)
        self.assertFalse(list(self.repo.glob('.pro-codewave.*')))

    def test_unset_without_file(self):
        self.assertEqual(self.config('unset', 'fail_on')[0], 0)
        self.assertFalse(list(self.repo.glob('.pro-codewave.*')))

    def test_keys_lists_every_key(self):
        out = self.run_cli('config', 'keys')[1]
        for name in config_store.KEYS:
            self.assertIn(name, out)

    def test_json_file_is_edited_as_json(self):
        path = self.repo / '.pro-codewave.json'
        path.write_text('{"fail_on": "low", "llm": {"model": "m"}}', encoding='utf-8')
        self.config('set', 'llm.max_diff_chars', '5')
        self.config('unset', 'llm.model')
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')),
                         {'fail_on': 'low', 'llm': {'max_diff_chars': 5}})

    def test_without_pyyaml_new_file_is_json(self):
        with mock.patch.object(config_store, '_yaml', return_value=None):
            self.assertEqual(self.config('set', 'fail_on', 'high')[0], 0)
        self.assertTrue((self.repo / '.pro-codewave.json').is_file())

    def test_without_pyyaml_existing_yaml_is_left_alone(self):
        path = self.repo / '.pro-codewave.yml'
        path.write_text('version: 1\n', encoding='utf-8')
        with mock.patch.object(config_store, '_yaml', return_value=None):
            code, _out, err = self.config('set', 'fail_on', 'high')
        self.assertEqual(code, 2)
        self.assertIn('pyyaml', err)
        self.assertEqual(path.read_text(encoding='utf-8'), 'version: 1\n')


@unittest.skipIf(yaml is None, 'pyyaml 필요')
class YamlEditTest(ConfigCommandBase):
    SOURCE = ('# 머리말\nversion: 1\nexclude:\n- a/**\n- b/**\n'
              'llm:\n  # 설명\n  model: ""\n  provider: none   # 주석\n\n'
              '# 끝\nfail_on: none   # 등급\n')

    def setUp(self):
        super().setUp()
        self.path = self.repo / '.pro-codewave.yml'
        self.path.write_bytes(self.SOURCE.encode('utf-8'))

    def load(self):
        return yaml.safe_load(self.path.read_text(encoding='utf-8'))

    def test_comments_and_other_keys_survive(self):
        for args in (('fail_on', 'high'), ('llm.provider', 'none'), ('exclude', 'c/**'), ('base', 'origin/x')):
            self.assertEqual(self.config('set', *args)[0], 0)
        text = self.path.read_text(encoding='utf-8')
        for kept in ('# 머리말', '# 설명', '# 주석', '# 끝', '# 등급'):
            self.assertIn(kept, text)
        data = self.load()
        self.assertEqual(data['exclude'], ['c/**'])
        self.assertEqual(data['llm'], {'model': '', 'provider': 'none'})
        self.assertEqual((data['fail_on'], data['base'], data['version']), ('high', 'origin/x', 1))

    def test_unset_block_and_last_child(self):
        self.config('unset', 'exclude')
        self.config('unset', 'llm.model')
        self.config('unset', 'llm.provider')
        self.assertEqual(self.load(), {'version': 1, 'fail_on': 'none'})

    def test_crlf_is_kept(self):
        self.path.write_bytes(self.SOURCE.replace('\n', '\r\n').encode('utf-8'))
        self.config('set', 'fail_on', 'low')
        raw = self.path.read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))

    def test_one_line_mapping_is_refused(self):
        self.path.write_text('llm: {model: m}\n', encoding='utf-8')
        self.assertEqual(self.config('set', 'llm.model', 'n')[0], 2)
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'llm: {model: m}\n')

    def test_shipped_example_accepts_every_key(self):
        example = Path(__file__).resolve().parent.parent / 'config.example.yml'
        self.path.write_bytes(example.read_bytes())
        for name, (accepted, _rejected) in CASES.items():
            with self.subTest(key=name):
                if trust.is_user_only(name, accepted[-1][1]):
                    continue
                self.assertEqual(self.config('set', name, accepted[-1][0])[0], 0)
                self.assertEqual(config_store.lookup(self.load(), name), accepted[-1][1])


class FailOnSettingTest(ConfigCommandBase):
    """`fail_on` 설정이 review 종료 코드에 반영되고, --fail-on 이 우선한다"""

    def setUp(self):
        super().setUp()
        (self.repo / 'run.py').write_text('requests.get(u, verify=False)\n', encoding='utf-8')  # pro-codewave:ignore

    def review(self, *args):
        return self.run_cli('review', '--working', '--repo-path', str(self.repo), *args)[0]

    def test_matrix(self):
        self.assertEqual(self.review(), 0)
        for setting, expected in (('none', 0), ('low', 1), ('high', 1), ('critical', 0), ('findings', 1)):
            with self.subTest(setting=setting):
                self.config('set', 'fail_on', setting, '--global')
                self.assertEqual(self.review(), expected)
                self.assertEqual(self.review('--fail-on', 'none'), 0)
                self.assertEqual(self.review('--fail-on', 'high'), 1)


if __name__ == '__main__':
    unittest.main()
