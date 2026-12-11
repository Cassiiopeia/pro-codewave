"""언어 폴더 구조 검사"""
import json
import tempfile
import unittest
from pathlib import Path

from procodewave.core import languages


class LanguageFolderTest(unittest.TestCase):
    def test_every_folder_is_complete(self):
        folders = [p for p in languages.LANGUAGES_DIR.iterdir() if p.is_dir() and not p.name.startswith('_')]
        self.assertEqual({p.name for p in folders}, set(languages.PROFILES))
        for folder in folders:
            spec = json.loads((folder / 'language.json').read_text(encoding='utf-8'))
            for key in ('order', 'extensions', 'markers', 'analyzers', 'fences'):
                self.assertIn(key, spec, f'{folder.name}: {key}')
            if (folder / 'rules.yml').exists():
                self.assertTrue(list((folder / 'examples').glob('*')), f'{folder.name}: 예시 없음')

    def test_java_marker_wins_over_node(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('package.json', 'pom.xml'):
                (Path(folder) / name).write_text('x', encoding='utf-8')
            self.assertEqual(languages.profile_by_marker(Path(folder)), 'java-web')
