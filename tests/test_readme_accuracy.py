"""README 정확도 표의 건수가 corpus 기준값과 같은지"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ReadmeAccuracyTest(unittest.TestCase):
    def test_counts_match_corpus_baseline(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        corpus = json.loads((ROOT / 'tests' / 'corpus.json').read_text(encoding='utf-8'))
        for name, spec in corpus.items():
            row = re.search(rf'^\|[^|]*\b{name}\b[^|]*\|\s*(?:\d+|-) → (\d+) \|', readme, re.M)
            self.assertTrue(row, name)
            self.assertEqual(int(row.group(1)), sum(spec['findings'].values()), name)
