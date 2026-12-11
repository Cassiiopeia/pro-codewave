"""이름 변경(#11) 잔재 방지: 모듈명·명령명·홈 경로·설치 대상 파일 (#13)"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 모듈·명령·경로 문자열이 들어가는 실행 파일 범위
SCAN = ['action.yml', 'setup.sh', 'setup.ps1', 'hooks', 'bin', 'extensions', 'skills', 'procodewave', 'README.md']
TEXT_SUFFIXES = {'', '.py', '.yml', '.sh', '.ps1', '.cmd', '.js', '.ts', '.md'}

FORBIDDEN = {
    '모듈명은 procodewave': r'-m pro-codewave\b',
    '홈 경로는 .pro-codewave': r'[~$/\\"\']\.procodewave\b|\.procodewave["\']',
    '명령명은 pro-codewave': r'command -v procodewave\b|prog="procodewave"|bin\\procodewave|["\']procodewave(\.cmd|\.ps1)?["\'],? *"procodewave',
}


def scanned_files():
    for name in SCAN:
        path = ROOT / name
        for file in ([path] if path.is_file() else sorted(path.rglob('*'))):
            if file.is_file() and file.suffix in TEXT_SUFFIXES and '__pycache__' not in file.parts:
                yield file


class RenameConsistency(unittest.TestCase):
    def test_no_stale_names(self):
        found = [f'{file.relative_to(ROOT)}:{number}: {why}'
                 for file in scanned_files()
                 for number, line in enumerate(file.read_text(encoding='utf-8', errors='ignore').splitlines(), 1)
                 for why, pattern in FORBIDDEN.items() if re.search(pattern, line)]
        self.assertEqual([], found)

    def test_windows_installer_copies_existing_files(self):
        script = (ROOT / 'setup.ps1').read_text(encoding='utf-8')
        names = re.search(r'foreach \(\$f in @\(([^)]*)\)\) \{\s*Copy-Item -LiteralPath \(Join-Path \$pkgRoot "bin', script).group(1)
        for name in re.findall(r'"([^"]+)"', names):
            self.assertTrue((ROOT / 'bin' / name).is_file(), name)


if __name__ == '__main__':
    unittest.main()
