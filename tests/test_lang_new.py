"""언어 폴더 구조와 lang new"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from procodewave import cli, cli_lang
from procodewave.core.languages import LANGUAGES_DIR


class LanguageStructureTest(unittest.TestCase):
    def test_every_language_has_definition_rules_and_examples(self):
        for folder in sorted(path for path in LANGUAGES_DIR.iterdir() if path.is_dir()):
            if folder.name in ('generic', '__pycache__'):
                continue
            self.assertEqual(cli_lang.structure_problems(folder), [], folder.name)

    def test_new_language_skeleton_lists_what_is_left(self):
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(cli_lang, 'LANGUAGES_DIR', Path(temporary)):
            self.assertEqual(cli.main(['lang', 'new', 'lua']), 0)
            folder = Path(temporary) / 'lua'
            self.assertEqual(json.loads((folder / 'language.json').read_text())['analyzers'], ['generic'])
            self.assertTrue((folder / 'examples').is_dir())
            self.assertTrue(cli_lang.structure_problems(folder))
            self.assertEqual(cli.main(['lang', 'new', 'lua']), 1)
            self.assertEqual(cli.main(['lang', 'new', '../x']), 2)
