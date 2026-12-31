import ast
import json
import unittest
from pathlib import Path

import procodewave
from procodewave.engine_table import API_ENGINE, ENGINES

ROOT = Path(__file__).resolve().parent.parent


class PackagingTest(unittest.TestCase):
    def test_package_metadata(self):
        with self.subTest('versions match'):
            package = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))
            pyproject = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
            self.assertEqual(package['version'], procodewave.__version__)
            self.assertIn(f'version = "{procodewave.__version__}"', pyproject)
        with self.subTest('npm excludes bytecode'):
            files = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['files']
            self.assertIn('!**/__pycache__', files)
        with self.subTest('the engine table is the only list of engines'):
            named = set(ENGINES) - {API_ENGINE}  # 'api' is also an ordinary word
            own = {'engine_table.py', 'llm_engines.py', 'llm_api.py', 'llm_cli.py', 'llm_copilot.py', 'llm_read.py'}
            found = [f'{path.name}:{node.lineno}'
                     for path in (ROOT / 'procodewave').rglob('*.py') if path.name not in own
                     for node in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
                     if isinstance(node, ast.Constant) and node.value in named]
            self.assertEqual([], found)
            action = (ROOT / 'action.yml').read_text(encoding='utf-8')
            listed = action.split('  llm-engine:\n', 1)[1].split('\n', 1)[0]
            for name, engine in ENGINES.items():
                self.assertEqual(engine.is_available_in_action, name in listed, name)
                for document in ('README.md', 'README.ko.md', 'config.example.yml'):
                    self.assertIn(name, (ROOT / document).read_text(encoding='utf-8'), document)


if __name__ == '__main__':
    unittest.main()
