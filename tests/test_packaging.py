import json
import re
import unittest
from pathlib import Path

import procodewave

ROOT = Path(__file__).resolve().parent.parent


class PackagingTest(unittest.TestCase):
    def test_versions_match(self):
        package = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))
        pyproject = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        self.assertEqual(package['version'], procodewave.__version__)
        self.assertIn(f'version = "{procodewave.__version__}"', pyproject)

    def test_readmes_show_current_version_and_existing_images(self):
        for name in ('README.md', 'README.ko.md'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertIn(f': v{procodewave.__version__} (', text, name)
            for image in re.findall(r'pro-codewave/main/(assets/[\w.-]+)', text):
                self.assertTrue((ROOT / image).is_file(), image)

    def test_readmes_document_format_choices_and_no_color(self):
        from procodewave.cli import build_parser

        review = build_parser()._subparsers._group_actions[0].choices['review']
        fmt = next(a for a in review._actions if '--format' in a.option_strings)
        usage = '--format ' + '|'.join(fmt.choices)
        for name in ('README.md', 'README.ko.md'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertIn(usage, text, name)
            self.assertIn('NO_COLOR', text, name)

    def test_npm_package_excludes_bytecode(self):
        files = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['files']
        self.assertIn('!**/__pycache__', files)

    def test_wrapper_python_floor_matches_pyproject(self):
        wrapper = (ROOT / 'bin' / 'pro-codewave.js').read_text(encoding='utf-8')
        self.assertIn('sys.version_info >= (3, 9)', wrapper)


if __name__ == '__main__':
    unittest.main()
