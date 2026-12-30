"""Download, verify and unpack the pinned Joern release.

The one installer of setup.sh, setup.ps1 and the Action: platform pick, free-space check,
resumable download, SHA-512 check, unpack with file modes, archive removal.
"""

import argparse
import hashlib
import os
import platform
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

JOERN_VERSION = "v4.0.722"
_RELEASE_URL = "https://github.com/joernio/joern/releases/download/" + JOERN_VERSION + "/"
# SHA-512 of each archive of the pinned release (change together with JOERN_VERSION)
_SHA512 = {
    "linux-x86_64": "7fa1b477fa3b51fbf884be56b6fc3b822c3d2c529c701e07107b7177c8add22f4356da12bdd8ec38949daea228ac01db5b76542933a37ab318e88f4cd15a590a",
    "linux-arm64": "a2df7d19a455f0153eb3ea9eb03ec6d3a6d1c3c462d2b5301073d2d63217344abed2643fee856fa17200e9e64370a09c063bf0d82db184aeb40338d92fe577a7",
    "macos-x86_64": "9ca3ed3196cab8e076e9c62c202649921e5b25a2e6ff136d1674da436927a40f84f59ee459ca11e8069b3b03cbeb52260d813c7050c8cd5e8a644568310aa8f8",
    "macos-arm64": "b89e6897f4374107bee6e991cd170920066800c42920df492bdaee1ceddb23dac54440f5ea4a5d926ce84625658977af07062c4e494fbc39cc6cec567ae95f7c",
    "windows-x86_64": "5b064f410149f0bdd25c682e42e833ceeda950d8b86bea753ec941a6237c7ea7c115047fca1bc2800c7adec509c6eacd4b3c5588b6a6d495235106c0e961c831",
    "windows-arm64": "e4350786ce6a08682fe96dcfb5a1a1f22b840e904c267d188ec94328888499cb352ddf4622c49584137c9d5ada36a2183fe3c68293e87807da4f45af5ea9af7a",
}
_SYSTEMS = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}
_MACHINES = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}

_DOWNLOAD_GIGABYTES = 1.8
# Archive (1.8 GB) and unpacked files (2.1 GB) exist at the same time
_REQUIRED_FREE_BYTES = 4_500_000_000
_DOWNLOAD_ATTEMPTS = 5
_RETRY_DELAY_SECONDS = 5
_CHUNK_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 60

EXIT_FAILED = 1
EXIT_CHECKSUM_MISMATCH = 2


class JoernInstallError(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_FAILED):
        super().__init__(message)
        self.exit_code = exit_code


def platform_key(system: Optional[str] = None, machine: Optional[str] = None) -> str:
    system = system or platform.system()
    machine = machine or platform.machine()
    key = f"{_SYSTEMS.get(system)}-{_MACHINES.get(machine.lower())}"
    if key not in _SHA512:
        raise JoernInstallError(f"no Joern download for {system} {machine}; pass --url to a joern-cli zip")
    return key


def _download(url: str, partial: Path) -> None:
    """Continue the partial file with a Range request; retry a dropped connection."""
    last_error: Exception = OSError("no attempt")
    for attempt in range(_DOWNLOAD_ATTEMPTS):
        start = partial.stat().st_size if partial.exists() else 0
        request = urllib.request.Request(url, headers={"User-Agent": "pro-codewave"})
        if start:
            request.add_header("Range", f"bytes={start}-")
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
                # A server that ignores Range sends the whole file again
                is_resumed = start and response.getcode() == 206
                expected = response.headers.get("Content-Length")
                received = 0
                with open(partial, "ab" if is_resumed else "wb") as output:
                    for chunk in iter(lambda: response.read(_CHUNK_BYTES), b""):
                        output.write(chunk)
                        received += len(chunk)
                if expected and received < int(expected):
                    raise OSError(f"connection closed after {received} of {expected} bytes")
                return
        except urllib.error.HTTPError as error:
            if error.code == 416:  # nothing left to send: the checksum decides
                return
            if error.code < 500:
                raise JoernInstallError(f"download failed: HTTP {error.code} for {url}")
            last_error = error
        except (OSError, urllib.error.URLError) as error:
            last_error = error
        print(f"[!] Download interrupted ({last_error}); retry {attempt + 1}/{_DOWNLOAD_ATTEMPTS}", flush=True)
        time.sleep(_RETRY_DELAY_SECONDS)
    raise JoernInstallError(f"download failed: {last_error}. Run setup again to continue where it stopped")


def _sha512(path: Path) -> str:
    digest = hashlib.sha512()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unpack(archive: Path, destination: Path) -> None:
    """Unpack into a temporary folder and move it in place, so a half-unpacked Joern never looks installed."""
    with tempfile.TemporaryDirectory(dir=destination) as stage:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(stage)
            if os.name != "nt":  # zipfile drops the executable bits
                for entry in bundle.infolist():
                    mode = (entry.external_attr >> 16) & 0o777
                    if mode & 0o111:
                        os.chmod(os.path.join(stage, entry.filename), mode)
        unpacked = Path(stage) / "joern-cli"
        if not unpacked.is_dir():
            raise JoernInstallError("the archive has no joern-cli folder")
        if sys.platform == "darwin":
            _use_system_readlink(unpacked)
        target = destination / "joern-cli"
        if target.exists():
            shutil.rmtree(target)
        os.replace(unpacked, target)


def _use_system_readlink(joern_folder: Path) -> None:
    """Joern's launchers call GNU greadlink on macOS, which needs coreutils; macOS readlink -f does the same."""
    for script in joern_folder.iterdir():
        if script.is_file():
            content = script.read_bytes()
            if b"greadlink -f" in content:
                script.write_bytes(content.replace(b"greadlink -f", b"readlink -f"))


def install(destination: Path, url: str = "") -> Path:
    """Install into <destination>/joern-cli and return the launcher. An existing install is kept."""
    launcher = destination / "joern-cli" / ("joern.bat" if os.name == "nt" else "joern")
    if launcher.exists():
        return launcher
    expected = ""
    if not url:
        key = platform_key()
        url = f"{_RELEASE_URL}joern-cli-{key}.zip"
        expected = _SHA512[key]
    destination.mkdir(parents=True, exist_ok=True)
    partial = destination / f"joern-download-{hashlib.sha256(url.encode()).hexdigest()[:12]}.part"
    present = partial.stat().st_size if partial.exists() else 0
    free = shutil.disk_usage(destination).free
    if free + present < _REQUIRED_FREE_BYTES:
        raise JoernInstallError(f"not enough free space in {destination}: Joern needs "
                                f"{_REQUIRED_FREE_BYTES / 1e9:.1f} GB while installing, {free / 1e9:.1f} GB is free")
    name = f"Joern {JOERN_VERSION}" if expected else "Joern"
    print(f"[*] Downloading {name} (about {_DOWNLOAD_GIGABYTES} GB): {url}", flush=True)
    _download(url, partial)
    if expected:
        if _sha512(partial) != expected:
            partial.unlink()
            raise JoernInstallError("the downloaded Joern archive does not match its SHA-512 checksum; "
                                    "it was deleted and nothing was installed. Run setup again",
                                    EXIT_CHECKSUM_MISMATCH)
    else:
        print("[!] Custom Joern URL: the archive is not checked against a known checksum", flush=True)
    try:
        _unpack(partial, destination)
    except zipfile.BadZipFile:
        partial.unlink()
        raise JoernInstallError("the downloaded file is not a zip archive; it was deleted")
    partial.unlink()
    return launcher


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Install the pinned Joern release")
    parser.add_argument("--dest", help="folder that receives joern-cli")
    parser.add_argument("--url", default="", help="another joern-cli zip (a mirror); not checksum-verified")
    parser.add_argument("--print-version", action="store_true", help="print the pinned version and exit")
    args = parser.parse_args(argv)
    if args.print_version:
        print(JOERN_VERSION)
        return 0
    if not args.dest:
        parser.error("--dest is required")
    try:
        print(f"[+] Joern: {install(Path(args.dest), args.url)}")
    except (JoernInstallError, OSError) as error:
        print(f"[!] Joern was not installed: {error}", file=sys.stderr)
        return getattr(error, "exit_code", EXIT_FAILED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
