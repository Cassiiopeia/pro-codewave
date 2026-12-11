"""파일 해시 증분 캐시, Finding.fingerprint (#10)"""
import tempfile
import unittest
from pathlib import Path

from procodewave.core.file_cache import parse_with_cache
from procodewave.core.finding import Finding


class IncrementalCache(unittest.TestCase):
    def test_reparses_only_changed_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, calls = Path(temporary), []
            first, second = root / 'a.xml', root / 'b.xml'
            first.write_text('a')
            second.write_text('b')

            def parse(path, content):
                calls.append(path.name)
                return {'size': len(content)}

            run = lambda: list(parse_with_cache(root / 'cache.json', [first, second], parse))
            self.assertEqual(2, len(run()))
            second.write_text('bb')
            self.assertEqual([{'size': 1}, {'size': 2}], [result for _, result in run()])
            self.assertEqual(['a.xml', 'b.xml', 'b.xml'], calls)


class Fingerprint(unittest.TestCase):
    def test_stable_across_line_moves(self):
        make = lambda line, evidence: Finding('r', 'low', 'defect', 'a.py', line, 'm', evidence=evidence).fingerprint
        self.assertEqual(make(1, 'x = 1'), make(9, '  x = 1'))
        self.assertNotEqual(make(1, 'x = 1'), make(1, 'x = 2'))


if __name__ == '__main__':
    unittest.main()
