"""C# > common call graph, from Roslyn. Only source text is read: no restore, no build, no MSBuild of the
reviewed repository. The walker in roslyn_walker/ is built once against the Roslyn inside the user's SDK."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from procodewave.core.callgraph import CallGraph, Function, RawCall, link_calls
from procodewave.core.trust import is_from_repository
from procodewave.engines.csharp_projects import ProjectMap
from procodewave.engines.dotnet_sdk import installed_dotnet
from procodewave.git_command import run_git
from procodewave.repository import get_procodewave_home
from procodewave.repository_files import SKIP_DIRS

_WALKER = Path(__file__).with_name('roslyn_walker')
_SKIPPED_FOLDERS = SKIP_DIRS | {'bin', 'obj', 'packages'}
_MAXIMUM_FILE_BYTES = 1_000_000
_MINIMUM_SDK_MAJOR = 8
_DEFAULT_TIMEOUT_SECONDS = 900
_BUILD_TIMEOUT_SECONDS = 300
_CONDITIONAL = re.compile(rb'^\s*#if\b', re.MULTILINE)


@dataclass
class Scan:
    graph: CallGraph
    entry_points: List[dict] = field(default_factory=list)
    findings: List[dict] = field(default_factory=list)
    failure: str = ''  # why nothing was checked


@dataclass
class Sdk:
    dotnet: str
    version: str
    root: Path


# variables that load other code into dotnet or add files to a build
_INJECTING_PREFIXES = ('DOTNET_ROOT', 'CORECLR_', 'COR_', 'COREHOST_', 'MSBUILD', 'CUSTOMBEFORE', 'CUSTOMAFTER',
                       'DIRECTORYBUILD')
_INJECTING_NAMES = {'DOTNET_STARTUP_HOOKS', 'DOTNET_ADDITIONAL_DEPS', 'DOTNET_SHARED_STORE', 'DOTNET_HOST_PATH'}


def _environment() -> Dict[str, str]:
    kept = {name: value for name, value in os.environ.items()
            if name.upper() not in _INJECTING_NAMES and not name.upper().startswith(_INJECTING_PREFIXES)}
    return {**kept, 'DOTNET_CLI_TELEMETRY_OPTOUT': '1', 'DOTNET_NOLOGO': '1',
            'DOTNET_SKIP_FIRST_TIME_EXPERIENCE': '1', 'DOTNET_GENERATE_ASPNET_CERTIFICATE': 'false'}


def _run(command: List[str], cwd: Path, timeout: int) -> Optional[str]:
    """None when it worked, otherwise the reason"""
    try:
        done = subprocess.run(command, cwd=str(cwd), env=_environment(), capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired:
        return f'exceeded {timeout} seconds'
    except OSError as error:
        return f'did not start ({type(error).__name__})'
    return None if done.returncode == 0 else f'exited with {done.returncode}'


def find_sdk(repo_root: Path) -> Optional[Sdk]:
    """PROCODEWAVE_DOTNET, then our own install, then PATH; never an executable inside the reviewed repository"""
    found = ((os.environ.get('PROCODEWAVE_DOTNET') or '').strip() or str(installed_dotnet() or '')
             or shutil.which('dotnet'))
    if not found or is_from_repository(found, repo_root):
        return None
    try:
        # outside the repository: its global.json must not choose the SDK
        listed = subprocess.run([found, '--list-sdks'], cwd=tempfile.gettempdir(), env=_environment(),
                                capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    sdks = []
    for version, folder in re.findall(r'^(\d[^ ]*) \[(.+)\]\s*$', listed, re.MULTILINE):
        numbers = tuple(int(n) for n in re.findall(r'\d+', version.split('-')[0]))
        if numbers and numbers[0] >= _MINIMUM_SDK_MAJOR:
            sdks.append((numbers, version, Path(folder).parent))
    if not sdks:
        return None
    _, version, root = max(sdks)
    return Sdk(os.path.abspath(found), version, root)


def _build_walker(sdk: Sdk) -> Optional[Path]:
    """walker.dll for this SDK and these sources, built into the user's tool folder once"""
    sources = sorted(p for p in _WALKER.iterdir() if p.suffix in ('.cs', '.csproj', '.props', '.targets'))
    digest = hashlib.sha256(sdk.version.encode() + b''.join(p.read_bytes() for p in sources)).hexdigest()[:16]
    home = get_procodewave_home() / 'tools' / 'roslyn-walker'
    target = home / digest
    if (target / 'walker.dll').is_file():
        return target / 'walker.dll'
    home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='procodewave-walker-') as folder:
        work = Path(folder)
        for source in sources:
            shutil.copyfile(source, work / source.name)
        (work / 'global.json').write_text(json.dumps({'sdk': {'version': sdk.version}}))
        reason = _run([sdk.dotnet, 'build', 'walker.csproj', '-c', 'Release', '-o', 'out'], work, _BUILD_TIMEOUT_SECONDS)
        if reason or not (work / 'out' / 'walker.dll').is_file():
            return None
        shutil.rmtree(target, ignore_errors=True)
        shutil.move(str(work / 'out'), str(target))
    return target / 'walker.dll'


def _wanted(path: str) -> bool:
    return path.endswith(('.cs', '.csproj', '.props', '.targets')) and not _SKIPPED_FOLDERS & set(path.split('/')[:-1])


def _stage(repo_root: Path, stage_dir: Path, commit_hash: Optional[str]) -> Dict[str, int]:
    """Copy C# sources and project files; links are skipped so nothing outside the repository is read"""
    counts = {'copied': 0, 'too_large': 0, 'conditional': 0}

    def add(relative: str, data: bytes) -> None:
        if len(data) > _MAXIMUM_FILE_BYTES:
            counts['too_large'] += 1
            return
        target = stage_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if relative.endswith('.cs'):
            counts['copied'] += 1
            counts['conditional'] += bool(_CONDITIONAL.search(data))

    if commit_hash:
        listed = run_git(repo_root, ['ls-tree', '-r', '-z', commit_hash])
        for entry in listed.stdout.split('\0') if listed.returncode == 0 else []:
            information, _, path = entry.partition('\t')
            # regular files only (no links, no submodules)
            if information.startswith('100') and _wanted(path) and '..' not in path.split('/'):
                shown = run_git(repo_root, ['show', f'{commit_hash}:{path}'])
                if shown.returncode == 0:
                    add(path, shown.stdout.encode('utf-8'))
        return counts
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in _SKIPPED_FOLDERS and not os.path.islink(os.path.join(root, d))]
        for name in files:
            source = Path(root) / name
            if _wanted(name) and not source.is_symlink():
                add(source.relative_to(repo_root).as_posix(), source.read_bytes())
    return counts


def load_export(data: dict, projects: ProjectMap, engine: str) -> Scan:
    functions = {f['id']: Function(unit=projects.unit_of(f['file']), **f) for f in data['functions']}
    graph = CallGraph(engine=engine, language='csharp', functions=functions,
                      calls=link_calls([RawCall(**c) for c in data['calls']], functions, data['parents'],
                                       projects.depends),
                      parents=data['parents'])
    return Scan(graph, data['entry_points'], data['findings'])


def _not_checked(engine: str, reason: str) -> Scan:
    graph = CallGraph(engine=engine, language='csharp', not_checked=[f'C# was not checked: {reason}'])
    return Scan(graph, failure=reason)


def scan(repo_root: Path, commit_hash: Optional[str] = None, timeout: int = _DEFAULT_TIMEOUT_SECONDS) -> Scan:
    """Stage sources > build the walker once > walk > link. A failure is reported in `not_checked`"""
    sdk = find_sdk(repo_root)
    if not sdk:
        return _not_checked('roslyn', f'no .NET SDK {_MINIMUM_SDK_MAJOR} or later (set PROCODEWAVE_DOTNET)')
    engine = f'roslyn (.NET SDK {sdk.version})'
    walker = _build_walker(sdk)
    if not walker:
        return _not_checked(engine, 'the walker did not build')
    with tempfile.TemporaryDirectory(prefix='procodewave-csharp-') as folder:
        work = Path(folder)
        stage_dir, export = work / 'source', work / 'export.json'
        stage_dir.mkdir()
        counts = _stage(Path(repo_root), stage_dir, commit_hash)
        if not counts['copied']:
            return _not_checked(engine, 'no source files')
        reason = _run([sdk.dotnet, 'exec', str(walker), str(stage_dir), str(sdk.root / 'packs'), str(export)],
                      work, timeout)
        if reason or not export.is_file():
            return _not_checked(engine, f'the walker {reason or "wrote no result"}')
        data = json.loads(export.read_text(encoding='utf-8'))
        if data['unresolved']:
            return _not_checked(engine, f"the .NET reference assemblies do not resolve {', '.join(data['unresolved'])}")
        result = load_export(data, ProjectMap.read(stage_dir), engine)
    if counts['too_large']:
        result.graph.not_checked.append(f"{counts['too_large']} C# files over {_MAXIMUM_FILE_BYTES} bytes were skipped")
    if counts['conditional']:
        result.graph.not_checked.append(
            f"{counts['conditional']} C# files have #if blocks; code for other build settings was not traced")
    return result


def build_call_graph(repo_root: Path, timeout: int = _DEFAULT_TIMEOUT_SECONDS) -> CallGraph:
    return scan(repo_root, timeout=timeout).graph
