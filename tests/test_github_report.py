import unittest

from procodewave import github_report as g


class Posting(unittest.TestCase):
    def test_sticky_updates_existing(self):
        calls = []

        def api(method, path, data=None):
            calls.append((method, path))
            if method == "GET":
                return [{"id": 1, "body": "x"}, {"id": 7, "body": g.MARKER + " old"}]
            return {"html_url": "u"}
        self.assertEqual(g.post_comment(api, "o/r", 3, "b"), "u")
        self.assertEqual(calls[-1], ("PATCH", "/repos/o/r/issues/comments/7"))


if __name__ == "__main__":
    unittest.main()
