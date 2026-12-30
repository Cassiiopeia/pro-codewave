"""Source of the libraries a repository uses, read from their wheels (downloaded, never installed or run).

The version comes from the lock file or pinned requirement nearest to the changed files (`versions.resolve`).
Only a package name and a version are sent, only to pypi.org, and only when `indexes.PackageSources` allows it.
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
from typing import Dict, List, Mapping, Optional, Sequence, Set, Tuple

from procodewave.analyzers.versions.resolve import Versions
from procodewave.core.lines import split_lines
from procodewave.repository_files import read_repository_lines

from .indexes import PackageSources, is_public, normalized

_MAXIMUM_BLOCKS = 3
_MAXIMUM_LINES = 300
_MAXIMUM_HOPS = 6
_DOWNLOAD_SECONDS = 120
_MAXIMUM_WHEEL_BYTES = 60_000_000
_MAXIMUM_UNPACKED_BYTES = 300_000_000
_MAXIMUM_MEMBER_BYTES = 3_000_000
_MAXIMUM_CACHE_BYTES = 300_000_000
_MAXIMUM_METADATA_BYTES = 30_000_000
_INDEX = 'https://pypi.org/pypi'
_STANDARD_LIBRARY_NAMES = ('cpython', 'python', 'stdlib')
# import names that differ from the distribution name
_DISTRIBUTIONS = {'yaml': 'pyyaml', 'pil': 'pillow', 'sklearn': 'scikit-learn', 'bs4': 'beautifulsoup4',
                  'cv2': 'opencv-python', 'dotenv': 'python-dotenv', 'jwt': 'pyjwt', 'dateutil': 'python-dateutil',
                  'openssl': 'pyopenssl', 'crypto': 'pycryptodome', 'github': 'pygithub'}
def _is_standard_module(name: str) -> bool:
    names = getattr(sys, 'stdlib_module_names', None)
    if names is not None:
        return name in names
    # Python 3.9 has no list: what sits in its standard library folder
    root = Path(sysconfig.get_paths()['stdlib'])
    return name in sys.builtin_module_names or (root / f'{name}.py').is_file() or (root / name / '__init__.py').is_file()


class _TooLarge(Exception):
    pass


def _read_limited(address: str, maximum: int) -> bytes:
    """The declared size is not trusted: one byte over the limit is enough to refuse"""
    with urllib.request.urlopen(address, timeout=_DOWNLOAD_SECONDS) as response:
        content = response.read(maximum + 1)
    if len(content) > maximum:
        raise _TooLarge
    return content


class Libraries:
    def __init__(self, repo_root: Path, cache_dir: Path, paths: Sequence[str] = (),
                 is_declared_allowed: bool = False, environment: Optional[Mapping[str, str]] = None):
        self.repo_root = Path(repo_root)
        self.cache_dir = Path(cache_dir)
        self.paths = [p for p in paths if p.endswith(('.py', '.pyi'))] or ([] if paths else ['_.py'])
        self.versions = Versions(self.repo_root, None)
        self.failures: Set[str] = set()
        self.sources = PackageSources(self.repo_root, is_declared_allowed, environment)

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
    def _wheel(self, key: str, version: Optional[str]) -> Tuple[Optional[Path], str, str]:
        """(cached or downloaded wheel, the version it is, why there is none)"""
        if version:
            cached = next(iter((self.cache_dir / key / version).glob('*.whl')), None)
            if cached:
                return cached, version, ''
        address = f'{_INDEX}/{key}/{version}/json' if version else f'{_INDEX}/{key}/json'
        try:
            metadata = json.loads(_read_limited(address, _MAXIMUM_METADATA_BYTES))
            # the latest release is cached under its number, so a newer one is picked up next time
            version = version or str(metadata['info']['version'])
            if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.!+-]*', version):
                return None, '', 'the index answered with an unreadable version'
            folder = self.cache_dir / key / version
            cached = next(iter(folder.glob('*.whl')), None)
            if cached:
                return cached, version, ''
            files = [f for f in metadata['urls'] if f['filename'].endswith('.whl')]
            if not files:
                return None, version, 'no wheel is published for it'
            chosen = min(files, key=lambda f: (not f['filename'].endswith('-none-any.whl'), f['size']))
            if not is_public(chosen['url']):
                return None, version, 'the file is not on pypi.org'
            content = _read_limited(chosen['url'], _MAXIMUM_WHEEL_BYTES)
            if hashlib.sha256(content).hexdigest() != chosen['digests']['sha256']:
                return None, version, 'the download does not match its checksum'
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(member.file_size for member in archive.infolist()) > _MAXIMUM_UNPACKED_BYTES:
                    return None, version, 'the wheel unpacks to too much'
        except _TooLarge:
            return None, version or '', 'the download is too large'
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
            self.failures.add(f'library source of {key} could not be read ({type(error).__name__})')
            return None, version or '', f'it could not be downloaded ({type(error).__name__})'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / Path(chosen['filename']).name
        target.write_bytes(content)
        self._trim(keep=target)
        return target, version, ''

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
        first = package.split('.')[0]
        if first in _STANDARD_LIBRARY_NAMES or _is_standard_module(first):
            return self._standard_library(package, words)
        module = first.replace('-', '_')
        key = normalized(_DISTRIBUTIONS.get(module.lower(), package))
        private = self.sources.why_not(key)
        if private:
            return '', f'not checked: {private}'
        version, note = self.version_of(key)
        wheel, release_version, reason = self._wheel(key, version)
        if release_version and not version:
            note = f'{note}: assumed version {release_version}'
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
        parts = module.split('.')
        if parts[0] == 'os' and (parts[1:] == ['path'] or words[0] == 'path'):
            files = [root / 'posixpath.py', root / 'ntpath.py']
            words = words[1:] if words[0] == 'path' and len(words) > 1 else words
        elif module in _STANDARD_LIBRARY_NAMES:
            files = sorted(root.glob('*.py'))
        else:
            target = root.joinpath(*parts)
            files = [target.parent / f'{target.name}.py', *sorted(target.glob('*.py'))]
        blocks: List[str] = []
        for file in files:
            if file.is_file():
                label = f'python: {file.relative_to(root).as_posix()}'
                blocks += _definitions(label, file.read_text(encoding='utf-8', errors='ignore'), words)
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
    lines = split_lines(text)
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
        lines = split_lines(text)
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
