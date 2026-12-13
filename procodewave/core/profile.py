"""`.pro-codewave.yml|.yaml|.json` loader + project auto-detection."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..i18n import t
from .languages import DEFAULT_ANALYZERS, EXTENSION_PROFILES, JAVA_MARKERS, profile_by_marker

PROFILE_FILENAMES = ('.pro-codewave.yml', '.pro-codewave.yaml', '.pro-codewave.json')
FAIL_ON_VALUES = ('none', 'low', 'medium', 'high', 'critical', 'findings')

class ProfileError(Exception):
    pass


@dataclass
class Profile:
    name: str
    analyzers: List[Tuple[str, Dict[str, Any]]]
    exclude: List[str] = field(default_factory=list)
    llm: Dict[str, Any] = field(default_factory=dict)
    fail_on: str = 'none'
    base: Optional[str] = None
    paths: List[Tuple[str, 'Profile']] = field(default_factory=list)  # (dir prefix, sub profile)
    notes: List[str] = field(default_factory=list)
    source: str = ''


def _parse_text(text: str, suffix: str, notes: List[str], label: str) -> Dict[str, Any]:
    if suffix != '.json':
        try:
            import yaml  # type: ignore
        except ImportError:
            yaml = None
        if yaml is not None:
            try:
                data = yaml.safe_load(text)
            except yaml.YAMLError as e:
                raise ProfileError(t('{label}: YAML syntax error: {error}', label=label, error=e))
            return data or {}
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError as e:
        if suffix == '.json':
            raise ProfileError(t('{label}: JSON syntax error: {error}', label=label, error=e))
        notes.append(t('{label}: not read because pyyaml is not installed (pip install pyyaml, or use .pro-codewave.json); '
                       'continuing with auto-detection', label=label))
        return {}


def load_profile_data(repo_root: Path, profile_path: Optional[str] = None) -> Tuple[Dict[str, Any], str, List[str]]:
    """Returns (raw dict, source path or '', notes). Explicit missing path raises ProfileError."""
    notes: List[str] = []
    if profile_path:
        p = Path(profile_path)
        if not p.is_absolute():
            p = Path(repo_root) / p
        if not p.is_file():
            raise ProfileError(t('Profile file not found: {path}', path=profile_path))
    else:
        p = next((Path(repo_root) / n for n in PROFILE_FILENAMES if (Path(repo_root) / n).is_file()), None)
        if p is None:
            return {}, '', notes
    data = _parse_text(p.read_text(encoding='utf-8-sig'), p.suffix.lower(), notes, p.name)
    if not isinstance(data, dict):
        raise ProfileError(t('{label}: the top level must be a mapping', label=p.name))
    return data, str(p), notes


_MAPPER_RE = re.compile(r'<!DOCTYPE\s+(?:mapper|sqlMap)\b|<mapper\s[^>]*\bnamespace\s*=|<sqlMap[\s>]')


def _is_sql_mapper(path: Path) -> bool:
    """MyBatis/iBatis mapper, so SQL checks also run in repositories without a build file (Ant etc.)."""
    try:
        with open(path, encoding='utf-8', errors='replace') as handle:
            return bool(_MAPPER_RE.search(handle.read(8192)))
    except OSError:
        return False


def detect_profile_names(base_dir: Path, changed_files: Iterable[str]) -> List[str]:
    """All languages of the changed files (most files first); guessed from build files when none."""
    counts: Dict[str, int] = {}
    java_skel = any((Path(base_dir) / n).is_file() for n in JAVA_MARKERS)
    for f in changed_files:
        ext = os.path.splitext(f)[1].lower()
        name = EXTENSION_PROFILES.get(ext)
        # webapp scripts and MyBatis/Spring config of Maven/Gradle projects
        if java_skel and ext in ('.js', '.xml'):
            name = 'java-web'
        elif ext == '.xml' and _is_sql_mapper(Path(base_dir) / f):
            name = 'java-web'
        if name:
            counts[name] = counts.get(name, 0) + 1
    if counts:
        return sorted(counts, key=lambda name: (-counts[name], name))
    return [profile_by_marker(Path(base_dir))]


def detect_profile_name(base_dir: Path, changed_files: Iterable[str]) -> str:
    return detect_profile_names(base_dir, changed_files)[0]


def normalize_analyzers(specs: Any, notes: List[str]) -> List[Tuple[str, Dict[str, Any]]]:
    out: List[Tuple[str, Dict[str, Any]]] = []
    if isinstance(specs, (str, dict)):
        specs = [specs]
    for spec in specs or []:
        if isinstance(spec, str):
            out.append((spec, {}))
        elif isinstance(spec, dict) and spec.get('name') and isinstance(spec.get('name'), str):
            out.append((spec['name'], {k: v for k, v in spec.items() if k != 'name'}))
        elif isinstance(spec, dict) and len(spec) == 1:
            (k, v), = spec.items()
            out.append((str(k), dict(v) if isinstance(v, dict) else {}))
        else:
            notes.append(t('Skipped an analyzers entry that could not be parsed: {entry}', entry=repr(spec)))
    return out


def build_profile(data: Dict[str, Any], repo_root: Path, changed_files: List[str],
                  base_dir: Optional[Path] = None, notes: Optional[List[str]] = None) -> Profile:
    notes = notes if notes is not None else []
    base_dir = Path(base_dir or repo_root)
    name = str(data.get('profile') or 'auto')
    names = [name]
    if name == 'auto':
        # mixed-language change: run the analyzers of every language
        names = detect_profile_names(base_dir, changed_files)
        name = '+'.join(names)
    if data.get('analyzers'):
        analyzers = normalize_analyzers(data['analyzers'], notes)
    else:
        merged = [a for n in names for a in DEFAULT_ANALYZERS.get(n, DEFAULT_ANALYZERS['generic'])]
        analyzers = [(a, {}) for a in dict.fromkeys(merged)]
    fail_on = str(data.get('fail_on') or 'none').lower()
    if fail_on not in FAIL_ON_VALUES:
        notes.append(t('Unknown fail_on value `{value}`; treated as none', value=fail_on))
        fail_on = 'none'
    exclude = data.get('exclude') or []
    if isinstance(exclude, str):
        exclude = [exclude]
    return Profile(
        name=name, analyzers=analyzers, exclude=[str(e) for e in exclude],
        llm=dict(data.get('llm') or {}),
        fail_on=fail_on, base=(str(data['base']) if data.get('base') else None), notes=notes,
    )


def resolve_profile(repo_root: Path, changed_files: List[str], profile_path: Optional[str] = None,
                    data: Optional[Dict[str, Any]] = None, source: str = '',
                    notes: Optional[List[str]] = None) -> Profile:
    """Build the effective profile (root + `paths:` overrides). Pass `data` to skip re-reading the file."""
    notes = list(notes or [])
    if data is None:
        data, source, load_notes = load_profile_data(repo_root, profile_path)
        notes += load_notes
    prof = build_profile(data, Path(repo_root), changed_files, notes=notes)
    prof.source = source
    paths = data.get('paths') or {}
    if isinstance(paths, dict):
        for prefix, sub in sorted(paths.items(), key=lambda kv: -len(str(kv[0]))):
            pre = str(prefix).replace('\\', '/').strip('/')
            sub = sub if isinstance(sub, dict) else {'profile': str(sub)}
            files = [f for f in changed_files if f == pre or f.startswith(pre + '/')]
            prof.paths.append((pre, build_profile(sub, Path(repo_root), files,
                                                  base_dir=Path(repo_root) / pre, notes=prof.notes)))
    return prof
