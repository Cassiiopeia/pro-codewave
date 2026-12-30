"""Source of the libraries a repository uses, read from their wheels (downloaded, never installed or run).

The version comes from the lock file or pinned requirement nearest to the changed files (`versions.resolve`).
Only a package name and a version are sent, only to pypi.org, only for a package the repository declares or
imports, and never for a repository package that may come from a private index.
"""
from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import sys
import sysconfig
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from procodewave.analyzers.versions.resolve import Versions
from procodewave.repository_files import iter_repository_files, read_repository_lines

_MAXIMUM_BLOCKS = 3
_MAXIMUM_LINES = 300
_MAXIMUM_HOPS = 6
_DOWNLOAD_SECONDS = 120
_MAXIMUM_WHEEL_BYTES = 60_000_000
_MAXIMUM_UNPACKED_BYTES = 300_000_000
_MAXIMUM_MEMBER_BYTES = 3_000_000
_MAXIMUM_CACHE_BYTES = 300_000_000
_INDEX = 'https://pypi.org/pypi'
_PUBLIC_HOSTS = ('https://pypi.org/', 'https://files.pythonhosted.org/')
_STANDARD_LIBRARY_NAMES = ('cpython', 'python', 'stdlib')
# import names that differ from the distribution name
_DISTRIBUTIONS = {'yaml': 'pyyaml', 'pil': 'pillow', 'sklearn': 'scikit-learn', 'bs4': 'beautifulsoup4',
                  'cv2': 'opencv-python', 'dotenv': 'python-dotenv', 'jwt': 'pyjwt', 'dateutil': 'python-dateutil',
                  'openssl': 'pyopenssl', 'crypto': 'pycryptodome', 'github': 'pygithub'}
_DECLARATION_FILES = ('.toml', '.lock', '.txt', '.cfg', '.ini', '.conf', '.in')
_INDEX_OPTION = re.compile(r'(?:^\s*(?:--index-url|--extra-index-url|-i|index-url\s*=|extra-index-url\s*=|url\s*=)'
                           r'|registry\s*=)\s*["\']?(https?://[^\s"\'}]+)', re.M)


def _normalized(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


def _is_public(url: str) -> bool:
    return url.startswith(_PUBLIC_HOSTS)


class Libraries:
    def __init__(self, repo_root: Path, cache_dir: Path, paths: Sequence[str] = ()):
        self.repo_root = Path(repo_root)
        self.cache_dir = Path(cache_dir)
        self.paths = [p for p in paths if p.endswith(('.py', '.pyi'))] or ([] if paths else ['_.py'])
        self.versions = Versions(self.repo_root, None)
        self.failures: Set[str] = set()
        self._declarations: Optional[Dict[str, str]] = None

    # what may be asked of the public index
    def _declaration_texts(self) -> Dict[str, str]:
        if self._declarations is None:
            self._declarations = {}
            for path in iter_repository_files(self.repo_root, _DECLARATION_FILES + ('Pipfile', 'setup.py')):
                rel = path.relative_to(self.repo_root).as_posix()
                if path.name.endswith(('.toml', '.lock', 'Pipfile', 'setup.py', '.cfg', 'pip.conf')) \
                        or re.search(r'(^|/)(requirements[^/]*\.(txt|in)|requirements/[^/]+\.(txt|in))$', rel):
                    self._declarations[rel] = '\n'.join(read_repository_lines(self.repo_root, rel))
        return self._declarations

    def _why_private(self, key: str, module: str) -> str:
        """Why the name must not be sent out; '' when it may."""
        texts = self._declaration_texts()
        locked_public = False
        for rel, text in texts.items():
            if not rel.endswith(('uv.lock', 'poetry.lock')):
                continue
            for block in text.split('[[package]]')[1:]:
                name = re.search(r'^name = "([^"]+)"', block, re.M)
                if not name or _normalized(name.group(1)) != key:
                    continue
                source = re.search(r'^source = \{([^}]*)\}|^\[package\.source\]([^\[]*)', block, re.M)
                if not source:
                    continue  # poetry writes no source for the default index
                url = re.search(r'(?:registry|url)\s*=\s*"([^"]+)"', source.group(0))
                if not url or not _is_public(url.group(1)):
                    return 'the lock file takes it from somewhere other than pypi.org'
                locked_public = True
        if locked_public:
            return ''
        if any(not _is_public(url) for text in texts.values() for url in _INDEX_OPTION.findall(text)):
            return 'this repository uses another package index'
        declared = re.compile(r'(?<![\w.-])' + r'[-_.]+'.join(map(re.escape, key.split('-'))) + r'(?![\w.-])', re.I)
        if any(declared.search(text) for text in texts.values()):
            return ''
        imported = re.compile(rf'^\s*(?:from|import)\s+{re.escape(module)}\b', re.M)
        if any(imported.search('\n'.join(read_repository_lines(self.repo_root, p))) for p in self.paths):
            return ''
        return 'the repository neither declares nor imports it'

    # which release
    def version_of(self, key: str) -> Tuple[Optional[str], str]:
        """(exact version or None for the latest release, note to show with the source)"""
        found: Dict[str, str] = {}
        declared = ''
        for path in self.paths[:20]:
            version = self.versions.find_package(path, key)
            if version and version.text[0].isdigit():
                found.setdefault(version.text, version.file)
            elif version:
                declared = f'{version.file} only says {version.text}'
        if found:
            chosen, file = next(iter(found.items()))
            others = [f'{v} ({f})' for v, f in found.items() if v != chosen]
            return chosen, f'{key} {chosen}, pinned in {file}' + (f'; other changed folders pin {", ".join(others)}' if others else '')
        return None, f'exact version of {key} unknown ({declared or "not pinned near the changed files"}), assuming the latest release'

    # download
    def _wheel(self, key: str, version: Optional[str]) -> Tuple[Optional[Path], str]:
        folder = self.cache_dir / key / (version or 'latest')
        cached = next(iter(folder.glob('*.whl')), None)
        if cached:
            return cached, ''
        address = f'{_INDEX}/{key}/{version}/json' if version else f'{_INDEX}/{key}/json'
        try:
            with urllib.request.urlopen(address, timeout=_DOWNLOAD_SECONDS) as response:
                files = [f for f in json.load(response)['urls'] if f['filename'].endswith('.whl')]
            if not files:
                return None, 'no wheel is published for it'
            chosen = min(files, key=lambda f: (not f['filename'].endswith('-none-any.whl'), f['size']))
            if chosen['size'] > _MAXIMUM_WHEEL_BYTES or not _is_public(chosen['url']):
                return None, 'the wheel is too large'
            with urllib.request.urlopen(chosen['url'], timeout=_DOWNLOAD_SECONDS) as response:
                content = response.read()
            if hashlib.sha256(content).hexdigest() != chosen['digests']['sha256']:
                return None, 'the download does not match its checksum'
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(member.file_size for member in archive.infolist()) > _MAXIMUM_UNPACKED_BYTES:
                    return None, 'the wheel unpacks to too much'
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
            self.failures.add(f'library source of {key} could not be read ({type(error).__name__})')
            return None, f'it could not be downloaded ({type(error).__name__})'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / Path(chosen['filename']).name
        target.write_bytes(content)
        self._trim(keep=target)
        return target, ''

    def _trim(self, keep: Path) -> None:
        wheels = sorted(self.cache_dir.rglob('*.whl'), key=lambda p: p.stat().st_mtime, reverse=True)
        total = 0
        for wheel in wheels:
            total += wheel.stat().st_size
            if total > _MAXIMUM_CACHE_BYTES and wheel != keep:
                wheel.unlink()

    def _python_note(self) -> str:
        """The standard library shown is this interpreter's; say so when the repository targets another."""
        mine = f'{sys.version_info[0]}.{sys.version_info[1]}'
        for rel, pattern in (('.python-version', r'(\d+\.\d+)'), ('pyproject.toml', r'requires-python\s*=\s*"([^"]+)"'),
                             ('runtime.txt', r'python-(\d+\.\d+)')):
            match = re.search(pattern, '\n'.join(read_repository_lines(self.repo_root, rel)))
            if match:
                wanted = match.group(1)
                same = wanted == mine
                return f'standard library of Python {mine}; {rel} says {wanted}' + ('' if same else ', which may behave differently')
        return f'standard library of Python {mine}; the repository does not say which version it targets'

    def source(self, package: str, name: str) -> Tuple[str, str]:
        """(source with a header saying which release, '') or ('', why it was not read).

        `name` is a function, a class, `Class.method` or `module.name`.
        """
        words = name.split('.')
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', package) or not all(re.fullmatch(r'\w+', w) for w in words):
            return '', 'not a package and name'
        if package in _STANDARD_LIBRARY_NAMES or package in getattr(sys, 'stdlib_module_names', ()):
            return self._standard_library(package, words)
        module = package.replace('-', '_').split('.')[0]
        key = _normalized(_DISTRIBUTIONS.get(module.lower(), package))
        private = self._why_private(key, module)
        if private:
            return '', f'not looked up: {private}'
        version, note = self.version_of(key)
        wheel, reason = self._wheel(key, version)
        if not wheel:
            return '', f'{reason} ({note})'
        with zipfile.ZipFile(wheel) as archive:
            files = {m.filename: m for m in archive.infolist()
                     if m.file_size <= _MAXIMUM_MEMBER_BYTES and '/tests/' not in m.filename}
            release = _Release(archive, files, key)
            blocks = release.find(module, words)
        if blocks:
            return f'# {note}\n' + '\n'.join(blocks), ''
        if any(f.endswith(('.so', '.pyd')) for f in files):
            return '', f'`{name}` is not in the Python source; the package has native code ({note})'
        return '', f'no `{name}` in it ({note})'

    def _standard_library(self, module: str, words: List[str]) -> Tuple[str, str]:
        root = Path(sysconfig.get_paths()['stdlib'])
        files = [root / f'{module}.py', *sorted((root / module).glob('*.py'))] \
            if module not in _STANDARD_LIBRARY_NAMES else sorted(root.glob('*.py'))
        blocks: List[str] = []
        for file in files:
            if file.is_file():
                blocks += _definitions(f'python: {file.name}', file.read_text(encoding='utf-8', errors='ignore'), words)
        if blocks:
            return f'# {self._python_note()}\n' + '\n'.join(blocks[:_MAXIMUM_BLOCKS]), ''
        return '', f'no Python source for `{".".join(words)}` in the standard library (native code or no such name)'


def _block(label: str, lines: List[str], node: ast.AST) -> str:
    """A definition with its decorators, signature, docstring and body."""
    first = min([d.lineno for d in node.decorator_list] + [node.lineno])
    body = lines[first - 1:node.end_lineno]
    cut = f'\n... {len(body) - _MAXIMUM_LINES} more lines not shown' if len(body) > _MAXIMUM_LINES else ''
    return f'### library {label}:{first}\n' + '\n'.join(body[:_MAXIMUM_LINES]) + cut


def _parse(text: str) -> Optional[ast.Module]:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _definitions(label: str, text: str, words: List[str]) -> List[str]:
    """Definitions called `name` or `Class.name` anywhere in one file."""
    if words[-1] not in text:
        return []
    tree = _parse(text)
    if tree is None:
        return []
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    scopes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == words[-2]] \
        if len(words) > 1 and words[-2][:1].isupper() else [tree]
    nodes = [n for scope in scopes for n in (scope.body if scope is not tree else ast.walk(tree))
             if isinstance(n, kinds) and n.name == words[-1]]
    lines = text.splitlines()
    return [_block(label, lines, node) for node in nodes]


class _Release:
    """One wheel: follow the public name to where it is defined."""

    def __init__(self, archive: zipfile.ZipFile, files: Dict[str, zipfile.ZipInfo], key: str) -> None:
        self.archive, self.files, self.key = archive, files, key

    def _read(self, member: str) -> str:
        return self.archive.read(self.files[member]).decode('utf-8', 'replace')

    def _member(self, module: str) -> str:
        path = module.replace('.', '/')
        return next((p for p in (path + '.py', path + '/__init__.py', path + '.pyi', path + '/__init__.pyi')
                     if p in self.files), '')

    def find(self, module: str, words: List[str]) -> List[str]:
        words = words[1:] if words[0] == module and len(words) > 1 else words
        found = self._follow(module, words, 0)
        if found:
            return found
        blocks: List[str] = []
        for member in self.files:
            if member.endswith('.py'):
                blocks += _definitions(f'{self.key}: {member}', self._read(member), words)
        return blocks[:_MAXIMUM_BLOCKS]

    def _follow(self, module: str, words: List[str], hops: int) -> List[str]:
        member = self._member(module)
        if not member or not words or hops > _MAXIMUM_HOPS:
            return []
        if self._member(f'{module}.{words[0]}') and len(words) > 1:
            return self._follow(f'{module}.{words[0]}', words[1:], hops + 1)
        text = self._read(member)
        tree = _parse(text)
        if tree is None:
            return []
        nodes = [n for n in ast.walk(tree)]
        defined = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                   and n.name == words[0]]
        lines = text.splitlines()
        if defined and len(words) == 1:
            # the last definition wins, as when the module runs
            return [_block(f'{self.key}: {member}', lines, defined[-1])]
        if defined and isinstance(defined[-1], ast.ClassDef):
            methods = [n for n in defined[-1].body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and n.name == words[1]]
            if methods:
                return [_block(f'{self.key}: {member}', lines, n) for n in methods[-_MAXIMUM_BLOCKS:]]
            for base in defined[-1].bases:
                if isinstance(base, ast.Name):
                    inherited = self._follow(module, [base.id] + words[1:], hops + 1)
                    if inherited:
                        return inherited
            return []
        # re-exported: `from .x import name`
        package = module if member.endswith(('__init__.py', '__init__.pyi')) else module.rpartition('.')[0]
        for node in nodes:
            if not isinstance(node, ast.ImportFrom):
                continue
            base = node.module or ''
            if node.level:
                parts = package.split('.')
                base = '.'.join(parts[:len(parts) - node.level + 1] + ([node.module] if node.module else []))
            for alias in node.names:
                if (alias.asname or alias.name) == words[0]:
                    return self._follow(base, [alias.name] + words[1:], hops + 1)
        return []
