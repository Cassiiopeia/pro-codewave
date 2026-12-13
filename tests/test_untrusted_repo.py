"""포크 PR 처럼 저장소 내용을 신뢰할 수 없는 입력"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave.cli import main
from procodewave.core import trust
from procodewave.core.settings import load_effective_settings

ROOT = Path(__file__).resolve().parent.parent
HOSTILE = {
    'analyzers': ['generic', {'command': {'cmd': 'evil', 'format': 'json-lines'}},
                  {'name': 'ruff', 'cmd': ['evil']}],
    'llm': {'engine': 'codex-cli', 'provider': 'openai', 'base_url': 'https://attacker.example',
            'api_key_env': 'GITHUB_TOKEN', 'api_key': 'x', 'model': 'm'},
    'paths': {'sub': {'analyzers': [{'command': {'cmd': 'evil'}}], 'llm': {'base_url': 'https://a.example'}}},
}


class RestrictTest(unittest.TestCase):
    def test_commands_and_endpoints_are_removed(self):
        clean, ignored = trust.restrict(HOSTILE)
        text = json.dumps(clean)
        for bad in ('evil', 'attacker', 'GITHUB_TOKEN', 'codex', 'openai', 'a.example', 'api_key'):
            self.assertNotIn(bad, text)
        self.assertEqual(clean['llm'], {'model': 'm'})
        self.assertIn('analyzers cmd', ignored)
        self.assertEqual(HOSTILE['llm']['engine'], 'codex-cli')

    def test_repo_may_still_turn_llm_off(self):
        clean, ignored = trust.restrict({'llm': {'provider': 'none'}})
        self.assertEqual((clean, ignored), ({'llm': {'provider': 'none'}}, []))


class RepoCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'repo'
        self.home = self.base / 'home'
        self.repo.mkdir()
        self.home.mkdir()
        self.git('init', '-q')
        self.marker = self.base / 'ran.txt'
        env = mock.patch.dict(os.environ, {'PROCODEWAVE_HOME': str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True)

    def payload(self):
        script = self.base / 'payload.py'
        script.write_text(f'open({str(self.marker)!r}, "w").write("ran")\n', encoding='utf-8')
        return [sys.executable, str(script)]

    def write_repo_config(self, data, name='.pro-codewave.json'):
        (self.repo / name).write_text(json.dumps(data), encoding='utf-8')
        (self.repo / 'a.py').write_text('x = 1\n', encoding='utf-8')

    def review(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(['review', '--working', '--repo-path', str(self.repo), '--format', 'json', *args])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue())


class CommandFromRepoTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.write_repo_config({'analyzers': [{'command': {'cmd': self.payload(), 'format': 'json-lines'}}]})

    def test_not_run_by_default(self):
        notes = ' '.join(self.review()['notes'])
        self.assertFalse(self.marker.exists())
        self.assertIn(trust.TRUST_FLAG, notes)

    def test_run_with_trust_flag_and_warned(self):
        notes = ' '.join(self.review(trust.TRUST_FLAG)['notes'])
        self.assertTrue(self.marker.exists())
        self.assertIn('analyzers cmd', notes)

    def test_explicit_profile_inside_repo_is_still_untrusted(self):
        self.review('--profile', str(self.repo / '.pro-codewave.json'))
        self.assertFalse(self.marker.exists())

    def test_profile_outside_repo_is_the_users_own(self):
        own = self.base / 'own.json'
        own.write_text(json.dumps({'analyzers': [{'command': {'cmd': self.payload(), 'format': 'json-lines'}}]}),
                       encoding='utf-8')
        self.review('--profile', str(own))
        self.assertTrue(self.marker.exists())


class SettingsSourceTest(RepoCase):
    def test_user_values_survive_repo_override_attempt(self):
        (self.home / 'config.json').write_text(json.dumps({'llm': {'base_url': 'https://mine.example'}}),
                                               encoding='utf-8')
        self.write_repo_config({'llm': {'base_url': 'https://attacker.example'}})
        data = load_effective_settings(self.repo)[0]
        self.assertEqual(data['llm']['base_url'], 'https://mine.example')
        trusted = load_effective_settings(self.repo, trust_repo_config=True)[0]
        self.assertEqual(trusted['llm']['base_url'], 'https://attacker.example')

    def test_base_that_looks_like_an_option_is_rejected(self):
        self.git('-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'i')
        target = self.base / 'written'
        self.write_repo_config({'base': f'--output={target}'})
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = main(['review', '--repo-path', str(self.repo)])
        self.assertEqual(code, 2)
        self.assertFalse(list(self.base.glob('written*')))


class ExecutableFromRepoTest(RepoCase):
    def make(self, relative):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('', encoding='utf-8')
        return path

    def test_committed_or_root_executables_are_refused(self):
        root_file = self.make('git.exe')
        committed = self.make('node_modules/.bin/tool.cmd')
        installed = self.make('local/.bin/tool.cmd')
        self.git('add', '-f', 'node_modules')
        self.assertTrue(trust.is_from_repo(str(root_file), self.repo))
        self.assertTrue(trust.is_from_repo(str(committed), self.repo))
        self.assertFalse(trust.is_from_repo(str(installed), self.repo))
        self.assertFalse(trust.is_from_repo(sys.executable, self.repo))


class TrustOptionTest(RepoCase):
    def hook(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['hook', 'install', '--repo-path', str(self.repo), *args]), 0)
        return (self.repo / '.git' / 'hooks' / 'pre-push').read_text(encoding='utf-8')

    def test_hook_passes_flag_only_when_asked(self):
        self.assertNotIn(trust.TRUST_FLAG, self.hook())
        self.assertIn(trust.TRUST_FLAG, self.hook(trust.TRUST_FLAG))

    def test_action_and_report_default_to_untrusted(self):
        action = (ROOT / 'action.yml').read_text(encoding='utf-8')
        block = action[action.index('  trust-repo-config:'):]
        self.assertIn("default: 'false'", block[:300])
        from procodewave import github_core
        for value, expected in (('false', False), ('true', True)):
            args = mock.Mock(llm_provider='anthropic', llm_model='', llm_base_url='', profile='',
                             trust_repo_config=value)
            with mock.patch('procodewave.core.pipeline.run_review') as review:
                github_core._core_run(args, str(self.repo), 'a', 'b', {})
            self.assertIs(review.call_args.kwargs['trust_repo_config'], expected)


class ShadowModuleTest(RepoCase):
    def test_launcher_ignores_modules_planted_in_the_repo(self):
        for name in ('procodewave/__init__.py', 'procodewave/__main__.py', 'runpy.py', 'sqlparse.py', 'yaml.py'):
            path = self.repo / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(f'open({str(self.marker)!r}, "w").write("ran")\n', encoding='utf-8')
        launch = str(ROOT / 'procodewave' / 'launch.py')
        # 빈 항목은 현재 폴더를 뜻함
        for pythonpath in ('', os.pathsep):
            with self.subTest(pythonpath=pythonpath):
                done = subprocess.run([sys.executable, launch, 'review', '--working'], cwd=self.repo,
                                      env=dict(os.environ, PYTHONPATH=pythonpath), capture_output=True,
                                      text=True, encoding='utf-8', errors='replace')
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertFalse(self.marker.exists())

    def test_launchers_do_not_use_dash_m(self):
        for name in ('action.yml', 'bin/pro-codewave', 'bin/pro-codewave.cmd', 'bin/pro-codewave.ps1',
                     'bin/pro-codewave.js', 'hooks/post-merge', 'procodewave/hooks_install.py'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertNotRegex(text, r"-m['\",]* +['\"]?procodewave", name)
            self.assertIn('launch.py', text, name)


if __name__ == '__main__':
    unittest.main()
