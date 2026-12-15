import io
import unittest
from contextlib import redirect_stdout

from procodewave import __version__, cli


class VersionTest(unittest.TestCase):
    def test_version_without_command(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exit_info:
            cli.main(["--version"])
        self.assertEqual(exit_info.exception.code, 0)
        self.assertEqual(output.getvalue(), f"pro-codewave {__version__}\n")
