import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / '.github' / 'scripts' / 'major_tag.sh'


def _shell():
    git = shutil.which('git')
    candidates = [shutil.which('sh')]
    if os.name == 'nt' and git:
        candidates.insert(0, str(Path(git).resolve().parent.parent / 'bin' / 'sh.exe'))
    return next((c for c in candidates if c and Path(c).is_file()), None)


@unittest.skipIf(_shell() is None, 'sh 필요')
class MajorTagTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if os.sys.version_info >= (3, 10) \
            else tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.origin = Path(temp.name) / 'origin.git'
        self.work = Path(temp.name) / 'work'
        self.git('init', '-q', '--bare', str(self.origin), cwd=temp.name)
        self.git('clone', '-q', str(self.origin), str(self.work), cwd=temp.name)

    def git(self, *args, cwd=None):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                              cwd=cwd or self.work, check=True, capture_output=True, text=True).stdout.strip()

    def release(self, tag, **env):
        self.git('commit', '-q', '--allow-empty', '-m', tag)
        self.git('tag', tag)
        self.git('push', '-q', 'origin', 'HEAD', tag)
        environment = {k: v for k, v in os.environ.items() if k != 'MOVE_MAJOR_TAG'}
        subprocess.run([_shell(), str(SCRIPT), tag], cwd=self.work, env=dict(environment, **env),
                       check=True, capture_output=True)

    def major(self):
        return self.git('ls-remote', 'origin', 'refs/tags/v1').split('\t')[0]

    def head(self):
        return self.git('rev-parse', 'HEAD')

    def test_created_when_missing(self):
        self.release('v1.0.0')
        self.assertEqual(self.major(), self.head())

    def test_kept_unless_option_is_on(self):
        self.release('v1.0.0')
        first = self.head()
        for env in ({}, {'MOVE_MAJOR_TAG': 'false'}, {'MOVE_MAJOR_TAG': ''}, {'MOVE_MAJOR_TAG': 'TRUE?'}):
            with self.subTest(env=env):
                self.release(f'v1.1.{len(self.git("tag").split())}', **env)
                self.assertEqual(self.major(), first)

    def test_moved_when_option_is_on(self):
        self.release('v1.0.0')
        self.release('v1.1.0', MOVE_MAJOR_TAG='true')
        self.assertEqual(self.major(), self.head())


if __name__ == '__main__':
    unittest.main()
