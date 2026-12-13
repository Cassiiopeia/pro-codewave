"""pre-push 훅 실제 push: 지적이 있으면 한 번만 실행하고 차단"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.hooks_install import install_hook


@unittest.skipIf(os.name == 'nt' or not shutil.which('sh'), 'POSIX sh 필요')
class PrePush(unittest.TestCase):
    def test_blocks_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            remote, work = Path(temporary) / 'remote.git', Path(temporary) / 'work'
            run = lambda *args: subprocess.run(['git', *args], cwd=temporary, capture_output=True, text=True, check=True)
            run('init', '-q', '--bare', str(remote))
            run('clone', '-q', str(remote), str(work))
            git = ['-C', str(work), '-c', 'user.name=t', '-c', 'user.email=t@t']
            (work / 'a.py').write_text('x = 1\n')
            run(*git, 'add', '.')
            run(*git, 'commit', '-qm', 'init')
            run(*git, 'push', '-q', 'origin', 'HEAD:main')
            install_hook(work, 'high')
            (work / 'a.py').write_text('password = "' + 'abcd1234' + 'efgh"\n')
            run(*git, 'commit', '-qam', 'change')
            environment = dict(os.environ, PATH=os.pathsep.join(['/usr/bin', '/bin']), PROCODEWAVE_HOME=temporary)
            pushed = subprocess.run(['git', *git, 'push', 'origin', 'HEAD:main'], capture_output=True, text=True, env=environment)
            output = pushed.stdout + pushed.stderr
            self.assertNotEqual(0, pushed.returncode, output)
            self.assertEqual(1, output.count('Check before merging'), output)
            self.assertNotIn('No module named', output)


if __name__ == '__main__':
    unittest.main()
