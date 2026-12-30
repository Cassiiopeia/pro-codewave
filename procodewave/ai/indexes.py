"""May a package name be sent to pypi.org? Company code must not leak the names of its own packages.

By default only a name a lock file places on pypi.org. With `library_lookup_declared` (user config) also a
declared name, and only when no other package index is configured in or around the repository. A name that is
merely imported is never sent.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Set, Tuple

from procodewave.repository_files import SKIP_DIRS, read_repository_lines

_PUBLIC_HOSTS = ('https://pypi.org/', 'https://files.pythonhosted.org/')
_VENDORED = SKIP_DIRS | {'.venv', 'venv', 'site-packages'}
_REQUIREMENT_FILE = re.compile(r'(^|/)(requirements[^/]*\.(txt|in)|requirements/[^/]+\.(txt|in))$')
_DELIVERY_FILE = re.compile(r'(^|/)([^/]*Dockerfile[^/]*|(docker-)?compose[^/]*\.ya?ml|\.github/.+\.ya?ml|\.gitlab-ci\.yml|'
                            r'azure-pipelines[^/]*\.yml|Jenkinsfile|Makefile|[^/]+\.sh|[^/]+\.env|\.env[^/]*|tox\.ini)$')
_CONFIG_FILE = re.compile(r'(^|/)(pip\.(conf|ini)|uv\.toml|\.pypirc|\.npmrc)$')
# an option that names a package index, and its value
_INDEX_OPTION = re.compile(
    r'(?:--(?:extra-)?index-url|--default-index|--find-links|(?:PIP|UV)_(?:EXTRA_|DEFAULT_)?INDEX(?:_URL)?|'
    r'(?<![\w-])(?:extra-)?index-url|\buv\b[^\n]*?--index)(?:\s*[=:]\s*|\s+)\[?\s*["\']?([^\s"\'\\,\]]+)|'
    r'(?<![\w-])-[if]\s+["\']?((?:https?:|\$)[^\s"\']+)')
# array and multi-line forms, and source tables: any address after these keys
_INDEX_BLOCK = re.compile(r'(?:extra-index-url|index-url|find-links)\s*=\s*(\[[^\]]*\]|(?:\s*\n?[ \t]+https?://\S+)+)|'
                          r'^\s*(?:url|registry|publish-url)\s*=\s*["\']?(https?://[^\s"\']+)', re.M)
_ENVIRONMENT = re.compile(r'^(PIP_INDEX_URL|PIP_EXTRA_INDEX_URL|PIP_FIND_LINKS|UV_INDEX_URL|UV_EXTRA_INDEX_URL|'
                          r'UV_DEFAULT_INDEX|UV_INDEX|UV_FIND_LINKS|POETRY_REPOSITORIES_.+)$')


def normalized(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


def is_public(url: str) -> bool:
    return url.startswith(_PUBLIC_HOSTS)


def _machine_configs(environment: Mapping[str, str]) -> List[Path]:
    """pip and uv settings of the user and the machine"""
    home = Path(environment.get('HOME') or environment.get('USERPROFILE') or Path.home())
    config = Path(environment.get('XDG_CONFIG_HOME') or home / '.config')
    paths = [home / '.pip' / 'pip.conf', home / 'pip' / 'pip.ini', config / 'pip' / 'pip.conf',
             home / 'Library' / 'Application Support' / 'pip' / 'pip.conf', Path(sys.prefix) / 'pip.conf',
             Path(sys.prefix) / 'pip.ini', Path('/etc/pip.conf'), Path('/etc/xdg/pip/pip.conf'),
             config / 'uv' / 'uv.toml', Path('/etc/uv/uv.toml')]
    for variable in ('APPDATA', 'PROGRAMDATA'):
        if environment.get(variable):
            paths += [Path(environment[variable]) / 'pip' / 'pip.ini', Path(environment[variable]) / 'uv' / 'uv.toml']
    for variable in ('PIP_CONFIG_FILE', 'UV_CONFIG_FILE'):
        if environment.get(variable):
            paths.append(Path(environment[variable]))
    return paths


def _names_other_index(text: str) -> bool:
    text = '\n'.join(line for line in text.split('\n') if not line.lstrip().startswith(('#', ';')))
    # a value that is not plainly pypi.org (a private host, a secret, a variable) counts as another index
    if any(not is_public(match.group(1) or match.group(2)) for match in _INDEX_OPTION.finditer(text)):
        return True
    return any(not is_public(url)
               for match in _INDEX_BLOCK.finditer(text)
               for url in re.findall(r'https?://[^\s"\',\]]+', match.group(1) or match.group(2)))


class PackageSources:
    def __init__(self, repo_root: Path, is_declared_allowed: bool = False,
                 environment: Optional[Mapping[str, str]] = None) -> None:
        self.repo_root = Path(repo_root)
        self.is_declared_allowed = is_declared_allowed
        self.environment = os.environ if environment is None else environment
        self._files: Optional[List[str]] = None
        self._locked: Optional[Tuple[Set[str], Set[str], Set[str]]] = None
        self._has_other_index: Optional[bool] = None

    def _repository_files(self) -> List[str]:
        if self._files is None:
            self._files = []
            for folder, folders, names in os.walk(self.repo_root):
                folders[:] = [f for f in folders if f not in _VENDORED]
                for name in names:
                    self._files.append((Path(folder) / name).relative_to(self.repo_root).as_posix())
        return self._files

    def _text(self, rel: str) -> str:
        return '\n'.join(read_repository_lines(self.repo_root, rel))

    def has_other_index(self) -> bool:
        if self._has_other_index is None:
            self._has_other_index = (
                any(_ENVIRONMENT.match(name) and any(not is_public(url) for url in re.split(r'[\s,]+', value.strip()) if url)
                    for name, value in self.environment.items())
                or any(_names_other_index(path.read_text(encoding='utf-8', errors='ignore'))
                       for path in _machine_configs(self.environment) if path.is_file())
                or any(_names_other_index(self._text(rel)) for rel in self._repository_files()
                       if _REQUIREMENT_FILE.search(rel) or _DELIVERY_FILE.search(rel) or _CONFIG_FILE.search(rel)
                       or rel.endswith(('pyproject.toml', 'Pipfile', 'setup.cfg'))))
        return self._has_other_index

    def _lock_sources(self) -> Tuple[Set[str], Set[str], Set[str]]:
        """(on pypi.org by the lock's own words, default index of poetry, from somewhere else)"""
        if self._locked is None:
            public: Set[str] = set()
            default: Set[str] = set()
            elsewhere: Set[str] = set()
            for rel in self._repository_files():
                name = rel.rsplit('/', 1)[-1]
                if name in ('uv.lock', 'poetry.lock'):
                    for block in self._text(rel).split('[[package]]')[1:]:
                        package = re.search(r'^name = "([^"]+)"', block, re.M)
                        if not package:
                            continue
                        source = re.search(r'^source = \{([^}]*)\}|^\[package\.source\]([^\[]*)', block, re.M)
                        if not source:
                            (default if name == 'poetry.lock' else elsewhere).add(normalized(package.group(1)))
                            continue
                        url = re.search(r'(?:registry|url)\s*=\s*"([^"]+)"', source.group(0))
                        (public if url and is_public(url.group(1)) else elsewhere).add(normalized(package.group(1)))
                elif name == 'Pipfile.lock':
                    public_names, other_names = self._pipfile_lock(rel)
                    public |= public_names
                    elsewhere |= other_names
            self._locked = public, default, elsewhere
        return self._locked

    def _pipfile_lock(self, rel: str) -> Tuple[Set[str], Set[str]]:
        try:
            data = json.loads(self._text(rel))
            urls = [source['url'] for source in data['_meta']['sources']]
            names: Dict[str, dict] = {**data.get('default', {}), **data.get('develop', {})}
        except (ValueError, KeyError, TypeError):
            return set(), set()
        is_all_public = bool(urls) and all(is_public(url) for url in urls)
        outside = {normalized(n) for n, e in names.items() if set(e) & {'git', 'path', 'file'}}
        inside = {normalized(n) for n in names} - outside
        return (inside, outside) if is_all_public else (set(), inside | outside)

    def _declared(self) -> Set[str]:
        """Names written as dependencies (only used when the user allows declared names)"""
        names: Set[str] = set()
        for rel in self._repository_files():
            if _REQUIREMENT_FILE.search(rel):
                for line in self._text(rel).split('\n'):
                    match = re.match(r'\s*([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*([=<>!~;#]|$)', line)
                    if match:
                        names.add(normalized(match.group(1)))
            elif rel.endswith('pyproject.toml'):
                names |= _pyproject_dependencies(self._text(rel))
        return names

    def why_not(self, package: str) -> str:
        """'' when the name may be sent to pypi.org, otherwise the reason"""
        key = normalized(package)
        public, default, elsewhere = self._lock_sources()
        if key in elsewhere:
            return 'the lock file takes it from somewhere other than pypi.org'
        if key in public and not (self.is_declared_allowed and self.has_other_index()):
            return ''
        is_known = key in default or (self.is_declared_allowed and key in self._declared())
        if not is_known:
            return 'no lock file confirms it is a public package'
        return 'another package index is configured' if self.has_other_index() else ''


def _pyproject_dependencies(text: str) -> Set[str]:
    """Names in dependency arrays and poetry dependency tables, not in any other list of the file"""
    names: Set[str] = set()
    private: Set[str] = set()
    section, is_in_array = '', False
    for line in text.split('\n'):
        line = line.split('#')[0].rstrip()
        header = re.match(r'^\s*\[+([^\]]+)\]+\s*$', line)
        if header and not is_in_array:
            section = header.group(1).strip()
            continue
        if section.startswith('tool.poetry') and section.endswith('dependencies'):
            match = re.match(r'^\s*["\']?([A-Za-z0-9][\w.-]*)["\']?\s*=\s*(.*)$', line)
            if match:
                is_local = re.search(r'\b(git|path|url|source)\s*=', match.group(2))
                (private if is_local else names).add(normalized(match.group(1)))
            continue
        if section == 'tool.uv.sources':
            match = re.match(r'^\s*["\']?([A-Za-z0-9][\w.-]*)["\']?\s*=', line)
            if match:
                private.add(normalized(match.group(1)))
            continue
        if not is_in_array:
            opened = re.match(r'^\s*([\w-]+)\s*=\s*\[(.*)$', line)
            if not opened or not (opened.group(1) in ('dependencies', 'dev-dependencies')
                                  or section in ('project.optional-dependencies', 'dependency-groups')):
                continue
            is_in_array, line = True, opened.group(2)
        for quoted in re.findall(r'["\']([^"\']+)["\']', line):
            match = re.match(r'\s*([A-Za-z0-9][\w.-]*)', quoted)
            if match:
                (private if '@' in quoted else names).add(normalized(match.group(1)))
        # brackets inside quotes are extras, not the end of the array
        is_in_array = ']' not in re.sub(r'"[^"]*"|\'[^\']*\'', '', line)
    return names - private
