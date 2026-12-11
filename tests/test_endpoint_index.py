"""엔드포인트 인덱스: 컨트롤러 <-> 화면 호출 연결, 캐시 재사용 결과 동일 (#10)"""
import tempfile
import unittest
from pathlib import Path

from procodewave.endpoint_indexer import build_endpoint_mapping


class EndpointIndex(unittest.TestCase):
    def test_links_and_is_stable_with_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            java, web = root / 'src/main/java', root / 'src/main/webapp'
            java.mkdir(parents=True)
            web.mkdir(parents=True)
            (java / 'UserController.java').write_text(
                '@Controller\npublic class UserController {\n  @RequestMapping("/user/list.do")\n  public String list() {\n  }\n}\n')
            (web / 'list.js').write_text('$.post("/user/list.do");\n')
            first = build_endpoint_mapping(root, root / 'cache/endpoint_mapping.json')
            self.assertEqual('list', first['user/list']['controllers'][0]['method'])
            self.assertEqual('src/main/webapp/list.js', first['user/list']['frontend_callers'][0]['file'])
            self.assertEqual(first, build_endpoint_mapping(root, root / 'cache/endpoint_mapping.json'))


if __name__ == '__main__':
    unittest.main()
