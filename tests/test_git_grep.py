"""git grep 정규식: macOS 의 -E 는 \\b, \\s 미지원 > 호출자 추적이 비던 문제"""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import git_ops
from procodewave.analyzers.java_web.impact import find_dynamic_callers


class CallerSearch(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'UserController.java').write_text(
            'public class UserController {\n  public String showUser(String id) {\n    return dao.findUser (id);\n  }\n}\n')
        for args in (['init', '-q'], ['add', '.']):
            subprocess.run(['git', '-C', str(self.root), *args], check=True)

    def test_finds_caller(self):
        callers = find_dynamic_callers('findUser', 'UserDao.java', self.root)
        self.assertTrue(any('showUser' in caller for caller in callers), callers)

    def test_finds_caller_without_pcre(self):
        original = git_ops.run_git

        def no_pcre(root, args):
            if '-P' in args:
                return subprocess.CompletedProcess(args, 128, '', 'fatal: cannot use Perl-compatible regexes')
            return original(root, args)

        with mock.patch.object(git_ops, 'run_git', no_pcre):
            self.test_finds_caller()


if __name__ == '__main__':
    unittest.main()
