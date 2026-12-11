"""Java 웹: 낮은 신뢰 항목의 기본값"""
import unittest

from procodewave.analyzers.java_web import convert_report


def _sql(snippet):
    report = {'security_warnings': [{'type': 'SQL_INJECTION_HINT', 'location': 'a.xml:3',
                                     'snippet': snippet, 'message': 'm'}]}
    return convert_report(report, [])[0].severity


class JavaWebDefaultsTest(unittest.TestCase):
    def test_order_by_substitution_is_low(self):
        self.assertEqual(_sql('ORDER BY ${sortColumn} ${sortOrder}'), 'low')
        self.assertEqual(_sql('order by name, ${sortColumn}'), 'low')

    def test_other_substitution_stays_high(self):
        self.assertEqual(_sql('WHERE id = ${id}'), 'high')
        self.assertEqual(_sql('WHERE id = ${id} ORDER BY name'), 'high')
