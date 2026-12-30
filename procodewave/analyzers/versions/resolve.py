"""Versions a repository really uses, read from its files. Unknown or ambiguous => None."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

from procodewave.repository_files import iter_repository_files, read_repository_lines

_LOCK_FILES = ('uv.lock', 'poetry.lock', 'Pipfile.lock')
_REQUIREMENTS = re.compile(r'^requirements[\w.-]*\.txt$')
# installed dependencies mention settings in their own docs
_VENDORED = {'.venv', 'venv', 'site-packages'}
# other places a project may declare packages; if one names it we do not know the version
_OTHER_DECLARATIONS = ('setup.py', 'setup.cfg', 'Pipfile', 'environment.yml')
_COMPOSE = re.compile(r'^(?:docker-)?compose[\w.-]*\.ya?ml$')
_IMAGE = re.compile(r'^\s*(?:-\s*)?image:\s*["\']?([^\s"\'#]+)')


@dataclass(frozen=True)
class Version:
    parts: Tuple[int, ...]
    text: str   # as written: '2.1.0' or '>=2.0'
    file: str
    line: int

    def is_at_least(self, changed_in: str) -> bool:
        wanted = parse_version(changed_in) or ()
        width = max(len(self.parts), len(wanted))
        return self.parts + (0,) * (width - len(self.parts)) >= wanted + (0,) * (width - len(wanted))


def parse_version(text: str) -> Optional[Tuple[int, ...]]:
    match = re.match(r'\s*v?(\d+(?:\.\d+)*)', text)
    return tuple(int(part) for part in match.group(1).split('.')) if match else None


def _normalize(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


class Versions:
    def __init__(self, repo_root: Path, commit_hash: Optional[str]) -> None:
        self.repo_root = repo_root
        self.commit_hash = commit_hash
        # repository-wide answers are read once per review, not once per changed file
        self._servers: Dict[str, Optional[Version]] = {}
        self._disabled: Dict[str, bool] = {}

    def read(self, rel_path: str) -> List[str]:
        return read_repository_lines(self.repo_root, rel_path, self.commit_hash)

    # python packages
    def find_package(self, source_file: str, package: str) -> Optional[Version]:
        """Nearest directory (source file upwards) that names the package decides. Lock > requirements > pyproject."""
        name = _normalize(package)
        for directory in PurePosixPath(source_file).parents:
            folder = self.repo_root / directory
            if not folder.is_dir():
                continue
            files = sorted(p.name for p in folder.iterdir() if p.is_file())
            # a `requirements/` folder counts as requirement files of its parent
            split = folder / 'requirements'
            nested = sorted(f'requirements/{p.name}' for p in split.glob('*.txt')) if split.is_dir() else []
            for tier in ([f for f in files if f in _LOCK_FILES],
                         [f for f in files if _REQUIREMENTS.match(f)] + nested,
                         [f for f in files if f == 'pyproject.toml']):
                found = [hit for f in tier for hit in self._scan((directory / f).as_posix(), name)]
                if not found:
                    continue
                # an unpinned or disagreeing declaration means the version is not known
                if any(hit is None for hit in found) or len({hit.parts for hit in found}) > 1:
                    return None
                return found[0]
            if any(self._mentions((directory / f).as_posix(), name) for f in files if f in _OTHER_DECLARATIONS):
                return None
        return None

    def _mentions(self, path: str, name: str) -> bool:
        return any(_normalize(word) == name for line in self.read(path)
                   for word in re.findall(r'[A-Za-z0-9][\w.-]*', line))

    def _scan(self, path: str, name: str) -> List[Optional[Version]]:
        lines = self.read(path)
        if path.endswith('Pipfile.lock'):
            return self._scan_pipfile_lock(path, lines, name)
        if path.endswith('.lock'):
            return self._scan_toml_lock(path, lines, name)
        return self._scan_declarations(path, lines, name)

    @staticmethod
    def _scan_toml_lock(path: str, lines: List[str], name: str) -> List[Optional[Version]]:
        found: List[Optional[Version]] = []
        current = ''
        for number, line in enumerate(lines, 1):
            match = re.match(r'(name|version)\s*=\s*"([^"]+)"', line)
            if not match:
                if line.startswith('['):
                    current = ''
                continue
            if match.group(1) == 'name':
                current = _normalize(match.group(2))
            elif current == name:
                parts = parse_version(match.group(2))
                found.append(Version(parts, match.group(2), path, number) if parts else None)
        return found

    @staticmethod
    def _scan_pipfile_lock(path: str, lines: List[str], name: str) -> List[Optional[Version]]:
        try:
            data = json.loads('\n'.join(lines))
        except ValueError:
            return []
        found: List[Optional[Version]] = []
        for section in ('default', 'develop'):
            for package, entry in (data.get(section) or {}).items():
                if _normalize(package) != name:
                    continue
                pinned = str(entry.get('version', '')).lstrip('=')
                parts = parse_version(pinned)
                found.append(Version(parts, pinned, path, 1) if parts else None)
        return found

    @staticmethod
    def _scan_declarations(path: str, lines: List[str], name: str) -> List[Optional[Version]]:
        """`pkg==1.2` is exact; `pkg>=1.2` gives the floor; anything else that names it is unknown."""
        is_toml = path.endswith('.toml')
        found: List[Optional[Version]] = []
        for number, line in enumerate(lines, 1):
            text = line.split('#')[0].strip()
            if not is_toml:
                declarations = [text]
            elif re.match(r'["\']?([\w.-]+)["\']?\s*=', text) and \
                    _normalize(re.match(r'["\']?([\w.-]+)', text).group(1)) == name:
                declarations = [name]  # table syntax (poetry): the constraint is not read
            else:
                # every quoted string, so `dependencies = ["a>=1", "b"]` on one line is read too
                declarations = [a or b for a, b in re.findall(r'"([^"]*)"|\'([^\']*)\'', text)]
            for declaration in declarations:
                match = re.match(r'([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*(.*)$', declaration.split(';')[0].strip())
                if not match or _normalize(match.group(1)) != name:
                    continue
                bound = re.match(r'(==|>=|~=)\s*(\d+(?:\.\d+)*)', match.group(2))
                if not bound:
                    found.append(None)
                    continue
                shown = bound.group(2) if bound.group(1) == '==' else bound.group(1) + bound.group(2)
                found.append(Version(parse_version(bound.group(2)) or (), shown, path, number))
        return found

    # server images
    def find_server(self, image_name: str) -> Optional[Version]:
        """Lowest tag among compose images; any unreadable tag means unknown."""
        if image_name not in self._servers:
            self._servers[image_name] = self._scan_compose(image_name)
        return self._servers[image_name]

    def _scan_compose(self, image_name: str) -> Optional[Version]:
        found: List[Version] = []
        for path in iter_repository_files(self.repo_root, ('.yml', '.yaml')):
            if not _COMPOSE.match(path.name):
                continue
            rel = path.relative_to(self.repo_root).as_posix()
            for number, line in enumerate(self.read(rel), 1):
                match = _IMAGE.match(line)
                if not match:
                    continue
                repository, _, tag = match.group(1).rpartition(':')
                if repository.split('/')[-1] != image_name:
                    continue
                parts = parse_version(tag)
                if not parts or '$' in match.group(1):
                    return None
                found.append(Version(parts, tag, rel, number))
        return min(found, key=lambda version: version.parts) if found else None

    def is_setting_disabled(self, setting: str) -> bool:
        """The repository turns the new default back off somewhere."""
        if setting not in self._disabled:
            self._disabled[setting] = self._scan_for_off(setting)
        return self._disabled[setting]

    def _scan_for_off(self, setting: str) -> bool:
        suffixes = ('.yml', '.yaml', '.json', '.py', '.env', '.sh', '.properties')
        off = re.compile(re.escape(setting) + r'.{0,20}?\b[Ff]alse\b')
        return any(off.search(line)
                   for path in iter_repository_files(self.repo_root, suffixes)
                   if not _VENDORED.intersection(path.relative_to(self.repo_root).parts)
                   for line in self.read(path.relative_to(self.repo_root).as_posix()))
