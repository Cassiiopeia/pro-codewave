import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.core.pipeline import run_review
from procodewave.core.profile import detect_profile_names

MYBATIS = ('<?xml version="1.0"?>\n<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" '
           '"http://mybatis.org/dtd/mybatis-3-mapper.dtd">\n<mapper namespace="a.M">\n'
           '<select id="s">\nSELECT * FROM T ORDER BY ID\n</select>\n</mapper>\n')
CASES = {
    'mybatis.xml': (MYBATIS, True),
    'no_doctype.xml': ('<mapper namespace="a.M"></mapper>\n', True),
    'ibatis.xml': ('<sqlMap namespace="a"></sqlMap>\n', True),
    'logback.xml': ('<configuration><appender name="a"/></configuration>\n', False),
    'mapper_word.xml': ('<beans><bean class="x.mapperScanner"/></beans>\n', False),
    'empty.xml': ('', False),
}


class MapperDetectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)

    def test_content_decides_without_build_file(self):
        for name, (body, is_mapper) in CASES.items():
            (self.repo / name).write_text(body, encoding='utf-8')
            with self.subTest(name=name):
                self.assertEqual('java-web' in detect_profile_names(self.repo, [name]), is_mapper)

    def test_missing_file(self):
        self.assertNotIn('java-web', detect_profile_names(self.repo, ['gone.xml']))

    def test_injection_is_found_in_repo_without_build_file(self):
        def git(*args):
            subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@example.com',
                            *args], check=True, capture_output=True)
        git('init', '-q')
        mapper = self.repo / 'sql' / 'M.xml'
        mapper.parent.mkdir()
        mapper.write_text(MYBATIS, encoding='utf-8')
        git('add', '-A')
        git('commit', '-qm', 'i')
        mapper.write_text(MYBATIS.replace('BY ID', 'BY ${sort}'), encoding='utf-8')
        result = run_review(self.repo, None, working=True)
        self.assertIn('java-web.sql-injection-hint', [f.rule_id for f in result.findings])


if __name__ == '__main__':
    unittest.main()
