"""C/C++ adapter on parser records: no Joern needed"""
import tempfile
import unittest
from pathlib import Path

from procodewave.engines import joern


def _graph(files, records):
    with tempfile.TemporaryDirectory() as folder:
        for name, text in files.items():
            path = Path(folder) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        export = '\n'.join('\t'.join(str(v) for v in record) for record in records)
        return joern.load_export(export, 'c', Path(folder))


def _callees(graph):
    return sorted((graph.functions[c.callee].file, c.certainty) for c in graph.calls)


class CFamilyTest(unittest.TestCase):
    PLATFORMS = {'unix/lock.c': 'void lock(void) {}\n', 'win/lock.c': 'void lock(void) {}\n',
                 'unix/loop.c': 'void run(void) { lock(); }\n', 'pool.c': 'void work(void) { lock(); }\n'}
    BODIES = [['F', 'lock', 'lock', 'unix/lock.c', 1, 1, ''], ['F', 'lock<duplicate>0', 'lock', 'win/lock.c', 1, 1, '']]

    def test_body_in_the_callers_folder_wins(self):
        graph = _graph(self.PLATFORMS, self.BODIES + [
            ['F', 'run', 'run', 'unix/loop.c', 1, 1, ''], ['C', 'run', 'lock', 'unix/loop.c', 1, '-', 'lock']])
        self.assertEqual([('unix/lock.c', 'certain')], _callees(graph))

    def test_platform_bodies_are_all_kept_as_one_of(self):
        graph = _graph(self.PLATFORMS, self.BODIES + [
            ['F', 'work', 'work', 'pool.c', 1, 1, ''], ['C', 'work', 'lock', 'pool.c', 1, '-', 'lock']])
        self.assertEqual([('unix/lock.c', 'one_of'), ('win/lock.c', 'one_of')], _callees(graph))

    def test_open_call_is_looked_up_in_the_enclosing_namespace(self):
        files = {'a.cc': 'namespace db {\nint size() { return 1; }\nint use() { return size(); }\n}\n'}
        graph = _graph(files, [['F', 'db.size:int()', 'size', 'a.cc', 2, 2, ''], ['F', 'db.use:int()', 'use', 'a.cc', 3, 3, ''],
                               ['C', 'db.use:int()', 'size', 'a.cc', 3, '-']])
        self.assertEqual([('a.cc', 'certain')], _callees(graph))

    def test_member_call_on_unknown_object_stays_open(self):
        files = {'a.cc': 'int size() { return 1; }\nint use(X x) { return x.size(); }\n'}
        graph = _graph(files, [['F', 'size:int()', 'size', 'a.cc', 1, 1, ''], ['F', 'use:int(X)', 'use', 'a.cc', 2, 2, ''],
                               ['C', 'use:int(X)', 'size', 'a.cc', 2, '']])
        self.assertEqual([], graph.calls)


if __name__ == '__main__':
    unittest.main()
