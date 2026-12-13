import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location('site_build', ROOT / 'site' / 'build.py')
site_build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(site_build)


class SiteTest(unittest.TestCase):
    def test_pages_link_to_each_other_and_to_existing_files(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / '_site'
            site_build.build(out)
            for page, other in (('index.html', 'ko.html'), ('ko.html', 'index.html')):
                text = (out / page).read_text(encoding='utf-8')
                self.assertIn(f'href="{other}"', text)
                for target in re.findall(r'(?:src|href)="((?!https?:|#)[^"]+)"', text):
                    self.assertTrue((out / target).is_file(), f'{page}: {target}')


if __name__ == '__main__':
    unittest.main()
