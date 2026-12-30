"""English by default, other languages through locales/<lang>.json (#52)"""
import ast
import json
import re
import string
import unittest
from pathlib import Path

from procodewave import i18n

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / 'procodewave'
HANGUL = re.compile('[ᄀ-ᇿㄱ-ㆎ가-힣]')
# lines that must stay Korean: patterns matching text written by earlier releases
ALLOWED_MARKER = 'legacy-korean'


def source_strings():
    """Every string literal passed to t(), tn() or N_(), plus the rule messages."""
    for path in PACKAGE.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('t', 'tn', 'N_'):
                args = node.args[1:3] if node.func.id == 'tn' else node.args[:1]
                for arg in args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        yield arg.value
    for name in ('analyzers/generic_rules.json', 'analyzers/java_web/rules.json', 'analyzers/versions/catalog.json'):
        for rule in json.loads((PACKAGE / name).read_text(encoding='utf-8'))['rules']:
            yield rule['message']


def placeholders(text):
    return sorted(field for _, field, _, _ in string.Formatter().parse(text) if field is not None)


class CatalogTest(unittest.TestCase):
    def test_every_source_string_is_translated_with_the_same_placeholders(self):
        sources = set(source_strings())
        self.assertGreater(len(sources), 100)
        for language in i18n.available_languages():
            if language == i18n.DEFAULT_LANGUAGE:
                continue
            catalog = json.loads((i18n.LOCALE_DIR / f'{language}.json').read_text(encoding='utf-8'))
            self.assertEqual(sorted(sources - set(catalog)), [], f'{language}: missing')
            self.assertEqual(sorted(set(catalog) - sources), [], f'{language}: unused')
            for source, translated in catalog.items():
                with self.subTest(language=language, source=source):
                    self.assertEqual(placeholders(source), placeholders(translated))


if __name__ == '__main__':
    unittest.main()
