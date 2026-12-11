"""리뷰 결과 화면"""
import unittest

from procodewave.core.finding import Finding
from procodewave.core.report_view import build_report_md, render_terminal

FINDING = Finding('r.x', 'high', 'security', 'a.py', 3, '파이프 | 포함 <tag>', evidence='x = 1')


class ReportView(unittest.TestCase):
    def test_same_message_is_grouped_with_links(self):
        findings = [Finding('r.x', 'medium', 'defect', 'src/a/B.java', line, '같은 내용') for line in (3, 9)]
        report = build_report_md('x', 'java-web', ['src/a/B.java'], findings, [], {}, 'https://h/o/r/blob/abc')
        self.assertIn('2곳', report)
        self.assertIn('(1종류)', report)
        self.assertIn('[9](https://h/o/r/blob/abc/src/a/B.java#L9)', report)

    def test_markdown_text_is_escaped(self):
        report = build_report_md('main...HEAD', 'python', ['a.py'], [FINDING], [], {})
        self.assertIn('병합 전 확인 필요: 1건', report)
        self.assertIn('파이프 | 포함 &lt;tag>', report)
        self.assertIn('<details open>', report)

    def test_empty_and_plain_terminal(self):
        self.assertIn('지적 사항 없음', build_report_md('x', 'generic', [], [], [], {}))
        screen = render_terminal('x', 'python', ['a.py'], [FINDING], [], is_colored=False)
        self.assertNotIn('\033[', screen)
        self.assertIn('a.py:3', screen)


if __name__ == '__main__':
    unittest.main()
