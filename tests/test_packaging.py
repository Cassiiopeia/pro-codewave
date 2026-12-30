import json
import unittest
from pathlib import Path

import procodewave

ROOT = Path(__file__).resolve().parent.parent


class PackagingTest(unittest.TestCase):
    def test_package_metadata(self):
        with self.subTest('versions match'):
            package = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))
            pyproject = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
            self.assertEqual(package['version'], procodewave.__version__)
            self.assertIn(f'version = "{procodewave.__version__}"', pyproject)
        with self.subTest('npm excludes bytecode'):
            files = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['files']
            self.assertIn('!**/__pycache__', files)


if __name__ == '__main__':
    unittest.main()
