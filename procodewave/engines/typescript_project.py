"""Path aliases and workspace packages, read as data from regular files inside the repository"""
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from procodewave.repository_files import SKIP_DIRS

_CONFIG_NAMES = ('tsconfig.json', 'jsconfig.json')
_MAXIMUM_CONFIG_BYTES = 1_000_000
_MAXIMUM_EXTENDS = 5
_DEPENDENCY_KEYS = ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies')
_FRAMEWORKS = ('express', 'next', 'react')


def _is_inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _read(path: Path, root: Path) -> Optional[str]:
    """None for a missing, linked or too large file and for anything outside the repository"""
    path = Path(os.path.normpath(path))
    try:
        if not _is_inside(path, root) or path.resolve() != path or not path.is_file():
            return None
        if path.stat().st_size > _MAXIMUM_CONFIG_BYTES:
            return None
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None


def _parse_json(text: Optional[str]) -> Dict[str, Any]:
    """JSON with comments and trailing commas (tsconfig), {} when it cannot be read"""
    if text is None:
        return {}
    strings_or_comments = r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/'
    text = re.sub(strings_or_comments, lambda m: m.group() if m.group().startswith('"') else ' ', text, flags=re.S)
    text = re.sub(r'"(?:\\.|[^"\\\n])*"|,(?=\s*[}\]])', lambda m: m.group() if m.group() != ',' else '', text)
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _table(manifest: Dict[str, Any], key: str) -> Dict[str, Any]:
    """A dependency table; {} when the manifest has something else there"""
    value = manifest.get(key)
    return value if isinstance(value, dict) else {}


def _check_tables(manifest: Dict[str, Any], path: str, notes: List[str]) -> None:
    if any(key in manifest and not isinstance(manifest[key], dict) for key in _DEPENDENCY_KEYS):
        notes.append(f'dependencies in {path} are not a table and were ignored')


def _alias_of(config: Path, root: Path, notes: List[str]) -> Optional[Dict[str, Any]]:
    """`paths` of one config file, following `extends` inside the repository"""
    current, base_url, paths, paths_base = config, None, None, None
    for _ in range(_MAXIMUM_EXTENDS):
        data = _parse_json(_read(current, root))
        options = data.get('compilerOptions') if isinstance(data.get('compilerOptions'), dict) else {}
        if base_url is None and isinstance(options.get('baseUrl'), str):
            base_url = current.parent / options['baseUrl']
        if paths is None and isinstance(options.get('paths'), dict):
            paths, paths_base = options['paths'], current.parent
        parent = data.get('extends')
        if paths is not None or not parent:
            break
        parent = parent if isinstance(parent, str) else ''
        target = Path(os.path.normpath(current.parent / parent))
        target = target if target.suffix == '.json' else target.with_name(target.name + '.json')
        if not parent.startswith('.') or _read(target, root) is None:
            notes.append(f'path aliases inherited by {config.relative_to(root).as_posix()} were not read')
            break
        current = target
    if paths is None:
        return None
    base = Path(os.path.normpath(base_url or paths_base))
    if not _is_inside(base, root):
        return None
    clean = {key: [v for v in values if isinstance(v, str)] for key, values in paths.items() if isinstance(values, list)}
    return {'base': base.relative_to(root).as_posix(), 'paths': clean}


def _workspace_patterns(root: Path, notes: List[str]) -> List[str]:
    patterns = _parse_json(_read(root / 'package.json', root)).get('workspaces') or []
    if isinstance(patterns, dict):
        patterns = patterns.get('packages') or []
    if not isinstance(patterns, list):
        notes.append('workspaces in package.json is not a list and was ignored')
        patterns = []
    pnpm = _read(root / 'pnpm-workspace.yaml', root)
    if pnpm:
        block = re.split(r'(?m)^packages:\s*$', pnpm)
        if len(block) > 1:
            patterns = patterns + re.findall(r"(?m)^\s*-\s*['\"]?([^'\"!\s#]+)", re.split(r'(?m)^\S', block[1])[0])
    return [p for p in patterns
            if isinstance(p, str) and Path(p).parts and not os.path.isabs(p) and '..' not in Path(p).parts]


def _matching(root: Path, pattern: str, notes: List[str]) -> List[Path]:
    try:
        return list(root.glob(pattern))
    except (ValueError, NotImplementedError, OSError):
        notes.append(f'workspace pattern {pattern!r} could not be read')
        return []


def describe_project(repo_root: Path) -> Dict[str, Any]:
    """{aliases: folder > paths, packages: folder > name, depends: name > names, frameworks: folder > names, has_root_manifest, notes}"""
    root = Path(repo_root).resolve()
    notes: List[str] = []
    aliases: Dict[str, Any] = {}
    frameworks: Dict[str, List[str]] = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(folder, d))]
        for name in _CONFIG_NAMES:
            if name in files:
                alias = _alias_of(Path(folder) / name, root, notes)
                if alias:
                    aliases[Path(folder).relative_to(root).as_posix()] = alias
                    break
        if 'package.json' in files:
            manifest = _parse_json(_read(Path(folder) / 'package.json', root))
            _check_tables(manifest, (Path(folder) / 'package.json').relative_to(root).as_posix(), notes)
            used = [n for n in _FRAMEWORKS if any(n in _table(manifest, key) for key in _DEPENDENCY_KEYS)]
            if used:
                frameworks[Path(folder).relative_to(root).as_posix()] = used
    manifests = {}
    for pattern in _workspace_patterns(root, notes):
        for folder in _matching(root, pattern, notes):
            manifest = _parse_json(_read(folder / 'package.json', root))
            if isinstance(manifest.get('name'), str):
                manifests[folder.relative_to(root).as_posix()] = manifest
    names = {m['name'] for m in manifests.values()}
    depends = {m['name']: sorted({d for key in _DEPENDENCY_KEYS for d in _table(m, key) if d in names})
               for m in manifests.values()}
    return {'aliases': aliases, 'packages': {f: m['name'] for f, m in manifests.items()},
            'depends': depends, 'frameworks': frameworks, 'has_root_manifest': (root / 'package.json').is_file(), 'notes': notes}
