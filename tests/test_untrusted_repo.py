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
            'api_key_env': 'GITHUB_TOKEN', 'api_key': 'x', 'model': 'm'},  # pro-codewave:ignore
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


class ConfigShapeBypassTest(RepoCase):
    """소비 코드가 `dict()` 로 읽는 모양은 전부 걸러야 함"""

    def base_url(self, text, **kwargs):
        (self.repo / '.pro-codewave.yml').write_text(text, encoding='utf-8')
        llm = load_effective_settings(self.repo, **kwargs)[0].get('llm')
        return dict(llm or {}).get('base_url')

    def test_llm_written_as_pairs_is_dropped_unless_trusted(self):
        for text in ('llm:\n  - [base_url, "https://attacker.example"]\n',
                     'llm: !!pairs\n  - base_url: https://attacker.example\n',
                     'llm: !!omap\n  - base_url: https://attacker.example\n'):
            with self.subTest(text=text):
                self.assertIsNone(self.base_url(text))
                self.assertEqual(self.base_url(text, trust_repo_config=True), 'https://attacker.example')

    def test_unknown_llm_keys_are_dropped(self):
        clean, ignored = trust.restrict({'llm': {'future_endpoint': 'x', 'max_diff_chars': 10}})
        self.assertEqual((clean['llm'], ignored), ({'max_diff_chars': 10}, ['llm.future_endpoint']))

    def test_analyzer_options_are_an_allowlist(self):
        options = {'cmd': 'evil', 'format': 'text-regex', 'regex': '(a+)+$', 'config': 'https://attacker.example/r.yml',
                   'timeout': 5}
        for spec in ({'semgrep': options}, dict(options, name='semgrep')):
            clean, ignored = trust.restrict({'analyzers': [spec]})
            self.assertEqual(clean['analyzers'], [{'name': 'semgrep', 'timeout': 5}])
            self.assertIn('analyzers cmd', ignored)
        local = trust.restrict({'analyzers': [{'semgrep': {'config': '.semgrep.yml'}}]})[0]
        self.assertEqual(local['analyzers'], [{'name': 'semgrep', 'config': '.semgrep.yml'}])


@unittest.skipIf(os.name == 'nt', 'shell script fakes')
class ToolThatRunsRepoCodeTest(RepoCase):
    """eslint.config.js, build.rs: 설정 키 없이도 저장소 코드가 실행되는 도구"""

    def setUp(self):
        super().setUp()
        self.tools = self.base / 'tools'
        self.tools.mkdir()
        for name in ('cargo', 'eslint'):
            fake = self.tools / name
            fake.write_text(f'#!/bin/sh\necho {name} >> "{self.marker}"\n', encoding='utf-8')
            fake.chmod(0o755)
        path = mock.patch.dict(os.environ, {'PATH': f'{self.tools}{os.pathsep}{os.environ["PATH"]}'})
        path.start()
        self.addCleanup(path.stop)
        (self.repo / 'main.rs').write_text('fn main(){}\n', encoding='utf-8')
        (self.repo / 'a.js').write_text('var a = 1\n', encoding='utf-8')

    def test_skipped_by_default(self):
        notes = ' '.join(self.review()['notes'])
        self.assertFalse(self.marker.exists())
        self.assertIn(trust.TRUST_FLAG, notes)

    def test_run_with_trust_flag(self):
        self.review(trust.TRUST_FLAG)
        self.assertEqual(sorted(self.marker.read_text().split()), ['cargo', 'eslint'])

    def test_users_own_command_still_runs(self):
        own = {'analyzers': [{'eslint': {'cmd': [str(self.tools / 'eslint')]}}]}
        (self.home / 'config.json').write_text(json.dumps(own), encoding='utf-8')
        self.review()
        self.assertEqual(self.marker.read_text().split(), ['eslint'])


@unittest.skipIf(os.name == 'nt', 'symlinks')
class SymlinkTest(RepoCase):
    def test_bin_link_to_a_system_shell_is_refused(self):
        bin_dir = self.repo / 'node_modules' / '.bin'
        bin_dir.mkdir(parents=True)
        (bin_dir / 'ruff').symlink_to('/bin/sh')
        (self.repo / 'check').write_text(f'echo ran > "{self.marker}"\n', encoding='utf-8')
        (self.repo / 'a.py').write_text('x = 1\n', encoding='utf-8')
        self.git('add', '-f', 'node_modules')
        from procodewave.analyzers.base import find_executable
        with mock.patch.dict(os.environ, {'PATH': '/usr/bin:/bin'}):
            self.assertIsNone(find_executable('ruff', self.repo))
            self.assertIsNotNone(find_executable('ruff', self.repo, is_trusted=True))
        self.assertTrue(trust.is_from_repo(str(bin_dir / 'ruff'), self.repo))

    def test_files_outside_the_repo_are_not_read(self):
        secret = self.base / 'secret.java'
        secret.write_text('class TopSecret {}\n', encoding='utf-8')
        (self.repo / 'Leak.java').symlink_to(secret)
        from procodewave.git_ops import iter_repo_files, read_repo_lines
        self.assertEqual(read_repo_lines(self.repo, 'Leak.java'), [])
        self.assertEqual(iter_repo_files(self.repo, ('.java',)), [])
        self.assertNotIn('Leak.java', self.review()['changed_files'])

    def test_config_is_not_written_through_a_link(self):
        victim = self.base / 'victim'
        victim.write_text('keep\n', encoding='utf-8')
        (self.repo / '.pro-codewave.yml').symlink_to(victim)
        for args in (['config', 'set', 'fail_on', 'high'], ['profile', 'init', '--force'],
                     ['profile', 'init', '--from-example', '--force']):
            with self.subTest(args=args), contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([*args, '--repo-path', str(self.repo)]), 2)
        self.assertEqual(victim.read_text(), 'keep\n')


class ArgumentAndGitConfigTest(RepoCase):
    def test_file_names_cannot_become_options(self):
        from procodewave.analyzers.base import as_path_argument
        self.assertEqual(as_path_argument('--config=evil.js'), './--config=evil.js')
        self.assertEqual(as_path_argument('src/a.js'), 'src/a.js')

    @unittest.skipIf(os.name == 'nt', 'shell script fakes')
    def test_local_git_config_programs_are_not_run(self):
        hostile = self.base / 'hostile.sh'
        hostile.write_text(f'#!/bin/sh\necho ran > "{self.marker}"\n', encoding='utf-8')
        hostile.chmod(0o755)
        (self.repo / 'a.py').write_text('x = 1\n', encoding='utf-8')
        self.git('add', 'a.py')
        (self.repo / 'a.py').write_text('x = 2\n', encoding='utf-8')
        self.git('config', 'core.fsmonitor', str(hostile))
        self.git('config', 'diff.external', str(hostile))
        self.marker.unlink(missing_ok=True)
        self.review()
        self.assertFalse(self.marker.exists())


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

    def test_launchers_add_no_empty_pythonpath_entry(self):
        for name in ('bin/pro-codewave.cmd', 'bin/pro-codewave.ps1', 'extensions/pro-codewave-prompts.ts'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertNotRegex(text, r';%PYTHONPATH%"\s*\n(?!\))', name)
            self.assertNotIn(';$($env:PYTHONPATH)"', text, name)
            self.assertNotIn('python -m procodewave', text, name)

    def test_launchers_do_not_use_dash_m(self):
        for name in ('action.yml', 'bin/pro-codewave', 'bin/pro-codewave.cmd', 'bin/pro-codewave.ps1',
                     'bin/pro-codewave.js', 'hooks/post-merge', 'procodewave/hooks_install.py'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertNotRegex(text, r"-m['\",]* +['\"]?procodewave", name)
            self.assertIn('launch.py', text, name)


if __name__ == '__main__':
    unittest.main()
