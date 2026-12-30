"""Source of the libraries the repository pins, read from their wheels (downloaded, never installed or run)"""
import ast
import hashlib
import json
import re
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Set

_MAXIMUM_BLOCKS = 3
_MAXIMUM_LINES = 120
_DOWNLOAD_SECONDS = 120
_MAXIMUM_WHEEL_BYTES = 60_000_000
_INDEX = 'https://pypi.org/pypi'
_LOCKED = re.compile(r'^name = "([^"]+)"\r?\nversion = "([^"]+)"', re.M)
_PINNED = re.compile(r'^\s*([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([A-Za-z0-9_.!+-]+)', re.M)


def _normalized(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


def pinned_versions(repo_root: Path) -> Dict[str, str]:
    """Package > exact version, from lock and requirement files of the repository"""
    versions: Dict[str, str] = {}
    for pattern, expression in (('uv.lock', _LOCKED), ('poetry.lock', _LOCKED), ('requirements*.txt', _PINNED),
                                ('requirements/*.txt', _PINNED)):
        for file in Path(repo_root).glob(pattern):
            if file.is_file() and not file.is_symlink():
                for name, version in expression.findall(file.read_text(encoding='utf-8', errors='ignore')):
                    versions.setdefault(_normalized(name), version)
    return versions


class Libraries:
    def __init__(self, repo_root: Path, cache_dir: Path):
        self.versions = pinned_versions(repo_root)
        self.cache_dir = Path(cache_dir)
        self.failures: Set[str] = set()

    def _wheel(self, package: str) -> Optional[Path]:
        """Cached wheel, or one downloaded from PyPI (only the package name and version are sent)"""
        key = _normalized(package)
        folder = self.cache_dir / key / self.versions.get(key, 'latest')
        cached = next(iter(folder.glob('*.whl')), None)
        if cached:
            return cached
        address = f'{_INDEX}/{key}/{self.versions[key]}/json' if key in self.versions else f'{_INDEX}/{key}/json'
        try:
            with urllib.request.urlopen(address, timeout=_DOWNLOAD_SECONDS) as response:
                files = [f for f in json.load(response)['urls'] if f['filename'].endswith('.whl')]
            chosen = min(files, key=lambda f: (not f['filename'].endswith('-none-any.whl'), f['size']))
            if chosen['size'] > _MAXIMUM_WHEEL_BYTES or not chosen['url'].startswith('https://'):
                raise ValueError('wheel too large')
            with urllib.request.urlopen(chosen['url'], timeout=_DOWNLOAD_SECONDS) as response:
                content = response.read()
            if hashlib.sha256(content).hexdigest() != chosen['digests']['sha256']:
                raise ValueError('checksum mismatch')
        except (OSError, ValueError, KeyError) as error:
            self.failures.add(f'library source of {key} could not be read ({type(error).__name__})')
            return None
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / Path(chosen['filename']).name
        target.write_bytes(content)
        return target

    def source(self, package: str, name: str) -> str:
        """Definitions called `name`, otherwise the functions that mention it"""
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', package) or not re.fullmatch(r'\w+', name):
            return ''
        wheel = self._wheel(package)
        if not wheel:
            return ''
        defined: List[str] = []
        mentioned: List[str] = []
        with zipfile.ZipFile(wheel) as archive:
            for member in archive.namelist():
                if not member.endswith('.py') or '/tests/' in member:
                    continue
                text = archive.read(member).decode('utf-8', 'replace')
                if name not in text:
                    continue
                lines = text.splitlines()
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    body = lines[node.lineno - 1:node.end_lineno]
                    is_named = node.name == name
                    if not is_named and (isinstance(node, ast.ClassDef) or not any(name in line for line in body)):
                        continue
                    block = f'### library {package}: {member}:{node.lineno}\n' + '\n'.join(body[:_MAXIMUM_LINES])
                    (defined if is_named else mentioned).append(block)
        return '\n'.join((defined or mentioned)[:_MAXIMUM_BLOCKS])
