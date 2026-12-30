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
    'llm.effort': ([('medium', 'medium'), ('XHIGH', 'xhigh')], ['', 'max']),
    'llm.base_url': ([('http://localhost:8000/v1', 'http://localhost:8000/v1')], ['localhost', 'file:///x', 'http://a b']),
    'llm.api_key_env': ([('MY_KEY_2', 'MY_KEY_2')], ['sk-abc123', 'lower_case', '']),
    'llm.max_diff_chars': ([('1', 1), ('50000', 50000)], ['0', '-1', '1.5', 'many']),
    'lang': ([('en', 'en'), ('KO', 'ko')], ['fr', '', 'ko_KR']),
}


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


    def test_refused_set_writes_nothing(self):
        with self.subTest('invalid value'):
            code, _out, err = self.config('set', 'fail_on', 'severe')
            self.assertEqual(code, 2)
            self.assertIn('severe', err)
            self.assertFalse(list(self.repo.glob('.pro-codewave.*')))
        with self.subTest('without pyyaml'):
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


if __name__ == '__main__':
    unittest.main()
