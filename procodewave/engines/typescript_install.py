"""The TypeScript compiler used for tracing: one pinned version, checked by sha512, never the repository's own

Only `lib/typescript.js` and the declaration files are unpacked from the npm tarball. No package script runs.
"""
import base64
import hashlib
import os
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

from procodewave.core.trust import is_from_repository
from procodewave.repository import get_procodewave_home

VERSION = '5.9.3'
_URL = f'https://registry.npmjs.org/typescript/-/typescript-{VERSION}.tgz'
_SHA512 = 'jl1vZzPDinLr9eUt3J/t7V6FgNEw9QjvBPdysz9KfQDD41fQrC2Y4vKQdiaUpFT4bXlb1RHhLpp8wtm6M5TgSw=='
_TIMEOUT_SECONDS = 60
_MAXIMUM_DOWNLOAD_BYTES = 40_000_000


def _is_wanted(name: str) -> bool:
    parts = name.split('/')
    if len(parts) != 3 or parts[:2] != ['package', 'lib']:
        return False
    return parts[2] == 'typescript.js' or (parts[2].startswith('lib.') and parts[2].endswith('.d.ts'))


def _download(folder: Path) -> Optional[str]:
    """None when `folder` now holds the compiler, otherwise the reason"""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='typescript-', dir=str(folder.parent)) as work:
        try:
            request = urllib.request.Request(_URL, headers={'User-Agent': 'pro-codewave'})
            with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
                data = response.read(_MAXIMUM_DOWNLOAD_BYTES + 1)
        except OSError as error:
            return f'TypeScript {VERSION} could not be downloaded ({type(error).__name__})'
        if base64.b64encode(hashlib.sha512(data).digest()).decode() != _SHA512:
            return f'TypeScript {VERSION} does not match its checksum and was not installed'
        archive = Path(work) / 'typescript.tgz'
        archive.write_bytes(data)
        unpacked = Path(work) / 'lib'
        unpacked.mkdir()
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                if member.isfile() and _is_wanted(member.name):
                    (unpacked / member.name.rsplit('/', 1)[1]).write_bytes(tar.extractfile(member).read())
        try:
            os.replace(unpacked, folder)
        except OSError:
            if not (folder / 'typescript.js').is_file():  # another run may have finished first
                shutil.rmtree(folder, ignore_errors=True)
                return f'TypeScript {VERSION} could not be saved'
    return None


def ensure_typescript(repo_root: Path) -> Tuple[Optional[Path], Optional[str]]:
    """(path of typescript.js, None), or (None, reason). Downloads once into the pro-codewave tools folder"""
    override = (os.environ.get('PROCODEWAVE_TYPESCRIPT_LIB') or '').strip()
    folder = Path(override) if override else get_procodewave_home() / 'tools' / f'typescript-{VERSION}'
    compiler = folder / 'typescript.js'
    if not compiler.is_file():
        if override:
            return None, 'PROCODEWAVE_TYPESCRIPT_LIB has no typescript.js'
        reason = _download(folder)
        if reason:
            return None, reason
    if is_from_repository(str(compiler), repo_root):
        return None, 'the TypeScript compiler inside the repository is never used'
    return compiler.resolve(), None
