"""언어 폴더 규칙과 예시의 짝 검사 (semgrep 없이 실행)"""
import collections
import re
import unittest

from procodewave.cli_lang import missed_by_patterns
from procodewave.core.languages import LANGUAGES_DIR

_RULE_ID = re.compile(r'^\s*-\s+id:\s*([\w.-]+)', re.M)
_ANNOTATION = re.compile(r'(?:#|//)\s*(ruleid|ok):\s*([\w.-]+)')
_MINIMUM_EXAMPLES = 2


class RuleExamplesTest(unittest.TestCase):
    def test_every_rule_has_positive_and_negative_examples(self):
        packs = list(LANGUAGES_DIR.glob('*/rules.yml'))
        self.assertTrue(packs)
        for pack in packs:
            counts = collections.Counter(
                found for example in (pack.parent / 'examples').iterdir()
                for found in _ANNOTATION.findall(example.read_text(encoding='utf-8')))
            for rule_id in _RULE_ID.findall(pack.read_text(encoding='utf-8')):
                for kind in ('ruleid', 'ok'):
                    self.assertGreaterEqual(counts[(kind, rule_id)], _MINIMUM_EXAMPLES,
                                            f'{pack.parent.name} {rule_id} {kind}')

    def test_fallback_patterns_catch_the_positive_examples(self):
        for pack in LANGUAGES_DIR.glob('*/rules.yml'):
            for example in (pack.parent / 'examples').iterdir():
                self.assertEqual(missed_by_patterns(example), [])
