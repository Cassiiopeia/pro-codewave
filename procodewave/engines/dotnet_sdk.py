"""Install the .NET SDK for C# tracing, only when the user asks: `python -m procodewave.engines.dotnet_sdk`.
From Microsoft's release metadata, checked against its SHA-512, into <home>/tools/dotnet."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from procodewave.engines import installer
from procodewave.repository import get_procodewave_home

_CHANNEL = '10.0'  # the current long term support release
_METADATA_URL = f'https://builds.dotnet.microsoft.com/dotnet/release-metadata/{_CHANNEL}/releases.json'
_DOWNLOAD_PREFIX = 'https://builds.dotnet.microsoft.com/'
_REQUIRED_FREE_BYTES = 1_500_000_000
_RUNTIMES = {'linux': 'linux', 'macos': 'osx', 'windows': 'win'}
_ARCHITECTURES = {'x86_64': 'x64', 'arm64': 'arm64'}


def installed_dotnet() -> Optional[Path]:
    folder = get_procodewave_home() / 'tools' / 'dotnet'
    launcher = next((folder / name for name in ('dotnet', 'dotnet.exe') if (folder / name).is_file()), None)
    return launcher


def pick_release(metadata: dict, system: str, arch: str, today: date) -> installer.Candidate:
    """Newest SDK that has been public long enough for a bad upload to be noticed"""
    runtime = f'{_RUNTIMES[system]}-{_ARCHITECTURES[arch]}'
    name = f'dotnet-sdk-{runtime}.' + ('zip' if system == 'windows' else 'tar.gz')
    newest_allowed = today - timedelta(days=installer.MINIMUM_RELEASE_AGE_DAYS)
    for release in metadata['releases']:
        sdk = release.get('sdk') or {}
        if date.fromisoformat(release['release-date']) > newest_allowed or '-' in sdk.get('version', '-'):
            continue
        for file in sdk['files']:
            if file['name'] == name and file['url'].startswith(_DOWNLOAD_PREFIX):
                return installer.Candidate(sdk['version'], name, file['url'], (('sha512', file['hash']),))
    raise installer.InstallError(f'no .NET SDK {_CHANNEL} download for {runtime}')


def _unpack(archive: Path, folder: Path) -> None:
    """Refuses members that would land outside the folder"""
    if archive.name.endswith('.zip'):
        with zipfile.ZipFile(archive) as source:
            source.extractall(folder)  # zipfile drops absolute and `..` paths
        return
    with tarfile.open(archive) as source:
        if hasattr(tarfile, 'data_filter'):
            source.extractall(folder, filter='data')
            return
        for member in source.getmembers():
            target = (folder / member.name).resolve()
            if folder.resolve() not in target.parents and target != folder.resolve():
                raise installer.InstallError(f'unsafe path in {archive.name}: {member.name}')
        source.extractall(folder)


def install() -> Path:
    destination = get_procodewave_home() / 'tools'
    destination.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(destination).free < _REQUIRED_FREE_BYTES:
        raise installer.InstallError(f'{_REQUIRED_FREE_BYTES / 1e9:.1f} GB of free space is needed')
    with urllib.request.urlopen(_METADATA_URL, timeout=60) as response:
        candidate = pick_release(json.load(response), *installer.current_platform(), date.today())
    print(f'[*] Downloading .NET SDK {candidate.version} (about 220 MB, 650 MB unpacked)', flush=True)
    partial = destination / f'{candidate.name}.partial'
    installer._download(candidate.url, partial)
    installer._verify(partial, candidate)
    with tempfile.TemporaryDirectory(dir=destination) as stage:
        archive = Path(stage) / candidate.name
        partial.replace(archive)
        _unpack(archive, Path(stage) / 'dotnet')
        shutil.rmtree(destination / 'dotnet', ignore_errors=True)
        shutil.move(str(Path(stage) / 'dotnet'), str(destination / 'dotnet'))
    return installed_dotnet()


def main(argv=None) -> int:
    argparse.ArgumentParser(description='Install the .NET SDK used to trace C#').parse_args(argv)
    try:
        print(f'[+] .NET SDK installed: {install()}')
    except (installer.InstallError, OSError) as error:
        print(f'[!] .NET SDK was not installed: {error}', file=sys.stderr)
        return getattr(error, 'exit_code', installer.EXIT_FAILED)
    return 0


if __name__ == '__main__':
    sys.exit(main())
