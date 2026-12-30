"""Test folders reach the parser under another name and come back as written"""
import unittest

from procodewave.engines import test_folders


class TestFoldersTest(unittest.TestCase):
    def test_dropped_folders_are_renamed_and_restored(self):
        for path in ('test/a.c', 'src/test/java/A.java', 'web/__tests__/a.js', 'Tests/a.kt'):
            staged = test_folders.staged_path(path)
            self.assertNotEqual(path, staged)
            self.assertEqual(path, test_folders.original_paths(staged))

    def test_other_names_stay(self):
        for path in ('testing/a.c', 'src/test.c', 'contest/a.java'):
            self.assertEqual(path, test_folders.staged_path(path))


if __name__ == '__main__':
    unittest.main()
