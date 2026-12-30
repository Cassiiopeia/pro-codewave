"""No secret value leaves the process, whichever tool reports it (ruff and bandit run when installed)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from procodewave.core.pipeline import run_review
from procodewave.core.sinks import render_json
from procodewave.core.trust import environment_for_tools
from procodewave.llm_review import review_commit

# built from pieces so that no scanner takes this file for a leak
SECRETS = {
    'password': 'hunter' + '2hunter2',
    'aws': 'AKIA' + 'ABCDEFGHIJKLMNOP',
    'token': 'ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4',
    'key line': 'MIIEowIBAAKCAQEA' + '1234567890abcdefgh',
    'korean': '비밀번호는절대' + '아님99',
    'url': 'S3cret' + 'UrlPw9',
    'unchanged': 'old-unchanged' + '-pw-77',
}


def _source() -> str:
    s = SECRETS
    return ('import subprocess\n'
            'password = "{unchanged}"\n'  # pro-codewave:ignore
            'db_password = "{password}"\n'  # pro-codewave:ignore
            'AWS_KEY = "{aws}"\n'  # pro-codewave:ignore
            'github_token = "{token}"\n'  # pro-codewave:ignore
            'secret = "{korean}"\n'  # pro-codewave:ignore
            'DATABASE_URL = "postgres://admin:{url}@db/x"\n'  # pro-codewave:ignore
            'KEY = """-----BEGIN RSA PRIVATE KEY-----\n{line}\n-----END RSA PRIVATE KEY-----"""\n'  # pro-codewave:ignore
            'subprocess.call("login --password={password}", shell=True)\n'  # pro-codewave:ignore
            ).format(line=s['key line'], **s)


class RedactionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self._git('init', '-q', '-b', 'main')
        (self.repo / 'app.py').write_text('password = "{}"\n'.format(SECRETS['unchanged']), encoding='utf-8')
        self._git('add', '-A')
        self._git('commit', '-qm', 'base')
        self._git('checkout', '-qb', 'work')
        (self.repo / 'app.py').write_text(_source(), encoding='utf-8')
        self._git('commit', '-qam', 'change')

    def _git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@localhost', *args],
                       check=True, capture_output=True)

    def _assert_hidden(self, name: str, text: str):
        for label, value in SECRETS.items():
            self.assertNotIn(value, text, '{} in {}'.format(label, name))
            self.assertNotIn(json.dumps(value)[1:-1], text, '{} (escaped) in {}'.format(label, name))

    def test_no_output_and_nothing_sent_to_the_llm_holds_a_value(self):
        result = run_review(self.repo, 'main')
        self.assertTrue(result.findings)
        for name, text in (('markdown', result.report_md), ('terminal', result.to_terminal(False)),
                           ('json', render_json(result)), ('sarif', json.dumps(result.to_sarif()))):
            self._assert_hidden(name, text)

        sent = []

        def answer(url, headers, payload):
            sent.append(json.dumps(payload, ensure_ascii=False))
            return {'content': [{'type': 'text', 'text': '## 1. a\nb\n## 2. c\n' + SECRETS['password']}]}

        diff = subprocess.run(['git', '-C', str(self.repo), 'diff', 'main'], capture_output=True, text=True,
                              encoding='utf-8').stdout
        reply = review_commit(diff, '', {'subject': 'password="{}"'.format(SECRETS['password'])},
                              api_key='k', http_post=answer)
        self._assert_hidden('llm request', sent[0])
        self._assert_hidden('llm answer', reply['markdown'])

    def test_import_path_of_tools_excludes_the_reviewed_folder(self):
        outside = str(Path(__file__).resolve().parent)
        os.environ['PYTHONPATH'], before = os.pathsep.join(['', '.', str(self.repo), outside]), \
            os.environ.get('PYTHONPATH')
        try:
            self.assertEqual(environment_for_tools(self.repo)['PYTHONPATH'], outside)
        finally:
            os.environ.pop('PYTHONPATH')
            if before is not None:
                os.environ['PYTHONPATH'] = before


if __name__ == '__main__':
    unittest.main()
