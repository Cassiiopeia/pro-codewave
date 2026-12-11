"""`.pro-codewave.yml|.yaml|.json` loader + project auto-detection."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

PROFILE_FILENAMES = ('.pro-codewave.yml', '.pro-codewave.yaml', '.pro-codewave.json')
FAIL_ON_VALUES = ('none', 'low', 'medium', 'high', 'critical', 'findings')

# profile name -> default analyzer list (used when `analyzers:` is not given)
DEFAULT_ANALYZERS: Dict[str, List[str]] = {
    'java-web': ['java-web', 'generic'],
    'python': ['generic', 'ruff', 'bandit'],
    'node': ['generic', 'eslint'],
    'go': ['generic', 'gosec'],
    'rust': ['generic', 'cargo-clippy'],
    'dotnet': ['generic'],
    'generic': ['generic'],
}

_EXT_PROFILE = {
    '.java': 'java-web', '.jsp': 'java-web', '.jspf': 'java-web', '.tag': 'java-web',
    '.py': 'python', '.pyi': 'python',
    '.js': 'node', '.jsx': 'node', '.mjs': 'node', '.cjs': 'node', '.ts': 'node', '.tsx': 'node',
    '.go': 'go', '.rs': 'rust', '.cs': 'dotnet', '.csproj': 'dotnet', '.vb': 'dotnet',
}
_JAVA_SKELETON = ('pom.xml', 'build.gradle', 'build.gradle.kts')
_SKELETON = (
    (_JAVA_SKELETON, 'java-web'),
    (('pyproject.toml', 'requirements.txt', 'setup.py', 'Pipfile'), 'python'),
    (('package.json',), 'node'),
    (('go.mod',), 'go'),
    (('Cargo.toml',), 'rust'),
)


class ProfileError(Exception):
    pass


@dataclass
class Profile:
    name: str
    analyzers: List[Tuple[str, Dict[str, Any]]]
    exclude: List[str] = field(default_factory=list)
    llm: Dict[str, Any] = field(default_factory=dict)
    sinks: Dict[str, Any] = field(default_factory=dict)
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
                raise ProfileError(f'{label}: YAML 구문 오류: {e}')
            return data or {}
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError as e:
        if suffix == '.json':
            raise ProfileError(f'{label}: JSON 구문 오류: {e}')
        notes.append(f'{label}: pyyaml 미설치로 읽지 못함 (pip install pyyaml 또는 .pro-codewave.json 사용) — 자동 감지로 진행')
        return {}


def load_profile_data(repo_root: Path, profile_path: Optional[str] = None) -> Tuple[Dict[str, Any], str, List[str]]:
    """Returns (raw dict, source path or '', notes). Explicit missing path raises ProfileError."""
    notes: List[str] = []
    if profile_path:
        p = Path(profile_path)
        if not p.is_absolute():
            p = Path(repo_root) / p
        if not p.is_file():
            raise ProfileError(f'프로파일 파일 없음: {profile_path}')
    else:
        p = next((Path(repo_root) / n for n in PROFILE_FILENAMES if (Path(repo_root) / n).is_file()), None)
        if p is None:
            return {}, '', notes
    data = _parse_text(p.read_text(encoding='utf-8-sig'), p.suffix.lower(), notes, p.name)
    if not isinstance(data, dict):
        raise ProfileError(f'{p.name}: 최상위는 매핑이어야 합니다')
    return data, str(p), notes


def detect_profile_name(base_dir: Path, changed_files: Iterable[str]) -> str:
    counts: Dict[str, int] = {}
    files = list(changed_files)
    java_skel = any((Path(base_dir) / n).is_file() for n in _JAVA_SKELETON)
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        name = _EXT_PROFILE.get(ext)
        if name == 'node' and java_skel and ext in ('.js',):
            name = 'java-web'  # webapp scripts of a Maven/Gradle project
        elif ext == '.xml' and java_skel:
            name = 'java-web'  # MyBatis / Spring config
        if name:
            counts[name] = counts.get(name, 0) + 1
    if counts:
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    for names, prof in _SKELETON:
        if any((Path(base_dir) / n).is_file() for n in names):
            return prof
    try:
        if any(Path(base_dir).glob('*.csproj')) or any(Path(base_dir).glob('*.sln')):
            return 'dotnet'
    except OSError:
        pass
    return 'generic'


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
            notes.append(f'analyzers 항목을 해석할 수 없어 건너뜀: {spec!r}')
    return out


def build_profile(data: Dict[str, Any], repo_root: Path, changed_files: List[str],
                  base_dir: Optional[Path] = None, notes: Optional[List[str]] = None) -> Profile:
    notes = notes if notes is not None else []
    base_dir = Path(base_dir or repo_root)
    name = str(data.get('profile') or 'auto')
    if name == 'auto':
        name = detect_profile_name(base_dir, changed_files)
    if data.get('analyzers'):
        analyzers = normalize_analyzers(data['analyzers'], notes)
    else:
        analyzers = [(n, {}) for n in DEFAULT_ANALYZERS.get(name, DEFAULT_ANALYZERS['generic'])]
    fail_on = str(data.get('fail_on') or 'none').lower()
    if fail_on not in FAIL_ON_VALUES:
        notes.append(f'fail_on 값 `{fail_on}` 은(는) 알 수 없어 none 으로 처리')
        fail_on = 'none'
    exclude = data.get('exclude') or []
    if isinstance(exclude, str):
        exclude = [exclude]
    return Profile(
        name=name, analyzers=analyzers, exclude=[str(e) for e in exclude],
        llm=dict(data.get('llm') or {}), sinks=dict(data.get('sinks') or {}),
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
