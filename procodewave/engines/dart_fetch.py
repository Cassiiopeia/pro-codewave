"""Opt-in: download the source archives named in pubspec.lock from pub.dev.

Nothing is installed or run. Only pub.dev is contacted, each archive must match the sha256 of the lock file,
and only .dart files and pubspec.yaml are written.
"""
import hashlib
import io
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Optional

_HOST = 'https://pub.dev/'
_MAXIMUM_ARCHIVE_BYTES = 50_000_000
# limits after unpacking: a small archive can expand without bound
_MAXIMUM_EXTRACTED_BYTES = 200_000_000
_MAXIMUM_EXTRACTED_FILES = 20_000
_TIMEOUT_SECONDS = 60


class _SameHostOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        if not new_url.startswith(_HOST):
            return None
        return super().redirect_request(request, fp, code, message, headers, new_url)


def _download(url: str) -> bytes:
    opener = urllib.request.build_opener(_SameHostOnly())
    with opener.open(url, timeout=_TIMEOUT_SECONDS) as response:
        return response.read(_MAXIMUM_ARCHIVE_BYTES + 1)


def _extract(archive: bytes, target: Path) -> None:
    """Regular files with a safe relative path only: no links, no `..`; raises when the package is too large"""
    total_bytes = total_files = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            is_wanted = path.name.endswith('.dart') or str(path) == 'pubspec.yaml'
            if not member.isfile() or not is_wanted or path.is_absolute() or '..' in path.parts or '\\' in member.name:
                continue
            total_bytes, total_files = total_bytes + member.size, total_files + 1
            if total_bytes > _MAXIMUM_EXTRACTED_BYTES or total_files > _MAXIMUM_EXTRACTED_FILES:
                raise tarfile.TarError('package is too large to unpack')
            (target / path).parent.mkdir(parents=True, exist_ok=True)
            (target / path).write_bytes(tar.extractfile(member).read())


def fetch_package(name: str, version: str, sha256: str, cache: Path, download=_download) -> Optional[Path]:
    """Folder of the package (without lib/ when it has no Dart code), None when not fetched or not matching"""
    target = cache / f'{name}-{version}-{sha256[:12]}'
    if (target / 'pubspec.yaml').is_file():
        return target
    staging = None
    try:
        archive = download(f'{_HOST}api/archives/{name}-{version}.tar.gz')
        if len(archive) > _MAXIMUM_ARCHIVE_BYTES or hashlib.sha256(archive).hexdigest() != sha256:
            return None
        cache.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=cache, prefix='unpacking-'))
        _extract(archive, staging)
        # the folder appears only when complete, so an interrupted run is not taken as "already there"
        if (staging / 'pubspec.yaml').is_file():
            staging.replace(target)
    except (OSError, EOFError, tarfile.TarError):
        return None
    finally:
        if staging:
            shutil.rmtree(staging, ignore_errors=True)
    return target if (target / 'pubspec.yaml').is_file() else None
