"""Safe copy of an untrusted Dart repository: .dart files only, package map written by us, no pub or build run.
analysis_options.yaml stays out: it can turn on analyzer plugins, which the server downloads and runs."""
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set
from urllib.parse import unquote, urlparse

from procodewave.engines.dart_fetch import fetch_package
from procodewave.repository_files import SKIP_DIRS

# Flutter keeps links and copies of packages in these
_SKIPPED_DIRS = frozenset(SKIP_DIRS) | {'.dart_tool', 'build', '.symlinks', '.plugin_symlinks', 'Pods'}
_PACKAGE_NAME = re.compile(r'^[A-Za-z0-9_]+$')
_VERSION = re.compile(r'^[0-9][0-9A-Za-z.+\-]*$')
_DEFAULT_LANGUAGE = '3.0'


@dataclass
class Mirror:
    root: Path
    files: List[str] = field(default_factory=list)          # repository relative .dart files
    missing_packages: List[str] = field(default_factory=list)
    has_flutter_sdk: bool = False
    needs_flutter: bool = False
    required_dart: str = ''  # highest lower bound of `environment: sdk:` in the repository
    fetched_packages: int = 0
    # unit (repository relative package folder, '.' for the root) > (package name, declared dependencies)
    repository_packages: Dict[str, tuple] = field(default_factory=dict)


def _walk(repo: Path, name_matches) -> List[Path]:
    """Regular files only: a link could point outside the repository"""
    found = []
    for folder, dirs, names in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in _SKIPPED_DIRS]
        found.extend(Path(folder) / n for n in names if name_matches(n) and not os.path.islink(os.path.join(folder, n)))
    return found


def flutter_root() -> Optional[Path]:
    configured = os.environ.get('FLUTTER_ROOT', '').strip()
    if configured:
        return Path(configured)
    found = shutil.which('flutter')
    return Path(found).resolve().parent.parent if found else None


def _pub_cache() -> Path:
    configured = os.environ.get('PUB_CACHE', '').strip()
    if configured:
        return Path(configured)
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', '')) / 'Pub' / 'Cache'
    return Path.home() / '.pub-cache'


def _entry(name: str, root: Path, language: str) -> Dict[str, str]:
    return {'name': name, 'rootUri': root.as_uri(), 'packageUri': 'lib/', 'languageVersion': language}


def _language_of(pubspec_text: str) -> str:
    """Lower bound of `environment: sdk:`"""
    found = re.search(r'^environment:\s*\n(?:[ \t].*\n)*?[ \t]+sdk:\s*[\'"]?\s*(?:\^|>=)?\s*(\d+\.\d+)',
                      pubspec_text, re.M)
    return found[1] if found else _DEFAULT_LANGUAGE


def declared_dependencies(pubspec_text: str) -> Set[str]:
    """Names under `dependencies:` and `dev_dependencies:`"""
    found: Set[str] = set()
    is_dependency_block = False
    for line in pubspec_text.split('\n'):
        if line and not line[0].isspace() and not line.startswith('#'):
            is_dependency_block = line.split(':')[0] in ('dependencies', 'dev_dependencies')
        elif is_dependency_block:
            entry = re.match(r'^  ([A-Za-z0-9_]+):', line)
            if entry:
                found.add(entry[1])
    return found


def version_key(version: str) -> List[int]:
    return [int(part) for part in re.findall(r'\d+', version)[:2]]


def _own_packages(repo: Path, mirror: Mirror) -> Dict[str, Dict[str, str]]:
    packages = {}
    for pubspec in sorted(_walk(repo, lambda n: n == 'pubspec.yaml'), key=lambda p: len(p.parts)):
        text = pubspec.read_text(encoding='utf-8', errors='replace')
        name = re.search(r'^name:\s*([A-Za-z0-9_]+)', text, re.M)
        if re.search(r'^\s+flutter:\s*\n\s+sdk:\s*flutter', text, re.M):
            mirror.needs_flutter = True
        mirror.required_dart = max(mirror.required_dart, _language_of(text), key=version_key)
        if name:
            folder = pubspec.parent.relative_to(repo).as_posix()
            mirror.repository_packages[folder] = (name[1], declared_dependencies(text))
        if name and name[1] not in packages:
            target = mirror.root / pubspec.parent.relative_to(repo)
            packages[name[1]] = _entry(name[1], target, _language_of(text))
    return packages


def _resolved_by_user(repo: Path, mirror: Mirror, packages: Dict[str, Dict[str, str]]) -> None:
    """A package map the owner already generated (we only read it)"""
    for config in _walk_configs(repo):
        try:
            entries = json.loads(config.read_text(encoding='utf-8'))['packages']
            for entry in entries:
                name, uri = entry['name'], entry['rootUri']
                if not _PACKAGE_NAME.match(name) or name in packages:
                    continue
                parsed = urlparse(uri)
                target = Path(unquote(parsed.path)) if parsed.scheme == 'file' else (config.parent / unquote(uri))
                target = target.resolve()
                if repo in target.parents or target == repo:
                    target = mirror.root / target.relative_to(repo)
                if (target / 'lib').is_dir():
                    packages[name] = _entry(name, target, str(entry.get('languageVersion') or _DEFAULT_LANGUAGE))
        except (OSError, ValueError, KeyError, TypeError):
            continue


def _walk_configs(repo: Path) -> List[Path]:
    pubspecs = _walk(repo, lambda n: n == 'pubspec.yaml')
    configs = [p.parent / '.dart_tool' / 'package_config.json' for p in pubspecs]
    # neither the file nor its folder may be a link: it could point outside the repository
    return [c for c in configs if c.is_file() and not c.is_symlink() and not c.parent.is_symlink()]


def _locked_packages(repo: Path, mirror: Mirror, packages: Dict[str, Dict[str, str]], fetch_cache: Optional[Path]) -> None:
    """Exact versions from pubspec.lock: from the pub cache, else downloaded when `fetch_cache` is given"""
    hosted = _pub_cache() / 'hosted' / 'pub.dev'
    missing = set()
    for lock in _walk(repo, lambda n: n == 'pubspec.lock'):
        blocks = re.split(r'^  (?=\S)', lock.read_text(encoding='utf-8', errors='replace'), flags=re.M)[1:]
        for block in blocks:
            name = block.split(':', 1)[0]
            version = re.search(r'^    version:\s*"?([^"\n]+)"?', block, re.M)
            if name in packages or not version or not _PACKAGE_NAME.match(name) or 'source: sdk' in block:
                continue
            target = hosted / f'{name}-{version[1]}'
            is_hosted = 'source: hosted' in block and bool(_VERSION.match(version[1]))
            if is_hosted and not (target / 'lib').is_dir() and fetch_cache:
                digest = re.search(r'^      sha256:\s*"?([0-9a-f]{64})"?', block, re.M)
                is_pub_dev = re.search(r'^      url:\s*"?https://pub\.(?:dev|dartlang\.org)/?"?\s*$', block, re.M)
                fetched = fetch_package(name, version[1], digest[1], fetch_cache) if digest and is_pub_dev else None
                if fetched:
                    target = fetched
                    mirror.fetched_packages += 1
                    if not (target / 'lib').is_dir():
                        continue  # native code only: no Dart types to resolve
            if is_hosted and (target / 'lib').is_dir():
                pubspec = target / 'pubspec.yaml'
                text = pubspec.read_text(encoding='utf-8', errors='replace') if pubspec.is_file() else ''
                packages[name] = _entry(name, target, _language_of(text))
            else:
                missing.add(name)
    mirror.missing_packages = sorted(missing - set(packages))


def _sdk_packages(mirror: Mirror, packages: Dict[str, Dict[str, str]]) -> None:
    root = flutter_root()
    if not root or not (root / 'packages' / 'flutter' / 'lib').is_dir():
        return
    mirror.has_flutter_sdk = True
    candidates = list((root / 'packages').iterdir()) + [root / 'bin' / 'cache' / 'pkg' / 'sky_engine']
    for folder in candidates:
        if (folder / 'lib').is_dir() and folder.name not in packages:
            text = (folder / 'pubspec.yaml').read_text(encoding='utf-8', errors='replace')
            packages[folder.name] = _entry(folder.name, folder, _language_of(text))


def unit_of(file: str, units: Dict[str, tuple]) -> str:
    """The innermost package folder that holds the file"""
    inside = [u for u in units if u == '.' or file.startswith(u + '/')]
    return max(inside, key=lambda u: 0 if u == '.' else len(u), default='')


def unit_dependencies(units: Dict[str, tuple]) -> Dict[str, List[str]]:
    """unit > units of the repository it declares (two folders may hold packages of one name)"""
    return {unit: [other for other, (name, _) in units.items() if name in wanted and other != unit]
            for unit, (_, wanted) in units.items()}


def build_mirror(repo: Path, target: Path, fetch_cache: Optional[Path] = None) -> Mirror:
    """`repo` and `target` must be resolved paths; `target` is an empty folder"""
    mirror = Mirror(root=target)
    for source in _walk(repo, lambda n: n.endswith('.dart')):
        relative = source.relative_to(repo)
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target / relative)
        mirror.files.append(relative.as_posix())
    packages = _own_packages(repo, mirror)
    _resolved_by_user(repo, mirror, packages)
    _locked_packages(repo, mirror, packages, fetch_cache)
    _sdk_packages(mirror, packages)
    (target / '.dart_tool').mkdir(exist_ok=True)
    config = {'configVersion': 2, 'packages': list(packages.values())}
    (target / '.dart_tool' / 'package_config.json').write_text(json.dumps(config), encoding='utf-8')
    return mirror
