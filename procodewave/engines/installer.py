"""Install an analysis engine from its GitHub releases without knowing file names in advance.

Order: newest release that passes a traced sample, then the version tested by us, and a working
install is kept. A file without a published checksum, or one that does not match, is never used.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

# A release is used only after this many days: time for a bad or replaced upload to be noticed
MINIMUM_RELEASE_AGE_DAYS = 3
# Older releases tried after the newest one fails its sample, before the pinned version
FALLBACK_RELEASES = 2
_RELEASES_LISTED = 20

_OS_ALIASES = {"linux": ("linux",), "macos": ("macos", "osx", "darwin", "mac"), "windows": ("windows", "win64", "win")}
_ARCH_ALIASES = {"x86_64": ("x86_64", "x86-64", "x64", "amd64"), "arm64": ("arm64", "aarch64")}
_SYSTEMS = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}
_CHECKSUM_SUFFIXES = {".sha512": "sha512", ".sha256": "sha256"}

# Archive and unpacked files exist at the same time
_REQUIRED_FREE_BYTES = 4_500_000_000
_DOWNLOAD_ATTEMPTS = 5
_RETRY_DELAY_SECONDS = 5
_CHUNK_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 60
_USER_AGENT = "pro-codewave"

EXIT_FAILED = 1
EXIT_CHECKSUM_MISMATCH = 2

_API_URL = "https://api.github.com/repos/{repository}/releases?per_page={count}"
_DOWNLOAD_PREFIX = "https://github.com/{repository}/releases/download/"


class InstallError(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_FAILED):
        super().__init__(message)
        self.exit_code = exit_code


class ChecksumMismatch(InstallError):
    def __init__(self, name: str):
        super().__init__(f"{name} does not match its published checksum; it was deleted and not installed",
                         EXIT_CHECKSUM_MISMATCH)


@dataclass(frozen=True)
class EngineSpec:
    name: str                          # shown in messages, names the state files
    repository: str                    # the only place downloads come from
    folder: str                        # folder under the destination
    launcher: str                      # file inside the folder ('.bat' is added on Windows)
    words: tuple                       # every one is part of the archive name
    pinned_version: str                # last version tested by us
    pinned_asset: str                  # its file name, with {platform}
    pinned_sha512: Dict[str, str]      # platform ('macos-arm64') > sha512
    can_check: Callable[[], bool]      # are the tools for the sample there
    check: Callable[[Path], Optional[str]]  # launcher > None, or why the sample failed
    prepare: Callable[[Path], None] = field(default=lambda folder: None)


@dataclass(frozen=True)
class Candidate:
    version: str
    name: str
    url: str
    checksums: tuple                   # (algorithm, hex digest or URL of a checksum file)


def current_platform(system: Optional[str] = None, machine: Optional[str] = None) -> tuple:
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    arch = next((key for key, aliases in _ARCH_ALIASES.items() if machine in aliases), None)
    if system not in _SYSTEMS or not arch:
        raise InstallError(f"no download for {system} {machine}; pass --url to an archive")
    return _SYSTEMS[system], arch


def _has_alias(name: str, aliases: tuple) -> bool:
    return any(re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", name) for alias in aliases)


def pick_asset(names: List[str], words: tuple, system: str, arch: str) -> Optional[str]:
    """Archive for this OS and CPU by pattern; an archive that names no platform at all as the last choice"""
    archives = [name for name in names if name.lower().endswith(".zip")
                and all(word in name.lower() for word in words)]
    for name in sorted(archives, key=len):
        if _has_alias(name.lower(), _OS_ALIASES[system]) and _has_alias(name.lower(), _ARCH_ALIASES[arch]):
            return name
    platform_words = sum(list(_OS_ALIASES.values()) + list(_ARCH_ALIASES.values()), ())
    return next((name for name in sorted(archives, key=len) if not _has_alias(name.lower(), platform_words)), None)


def _request(url: str, headers: Optional[dict] = None) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, **(headers or {})})


def list_candidates(spec: EngineSpec, now: Optional[float] = None) -> List[Candidate]:
    """Releases old enough to use, newest first. Raises OSError when the API cannot be read (offline, rate limit)"""
    system, arch = current_platform()
    token = os.environ.get("GITHUB_TOKEN")
    url = _API_URL.format(repository=spec.repository, count=_RELEASES_LISTED)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with urllib.request.urlopen(_request(url, headers), timeout=_TIMEOUT_SECONDS) as response:
        releases = json.load(response)
    newest_allowed = (now or time.time()) - MINIMUM_RELEASE_AGE_DAYS * 86400
    prefix = _DOWNLOAD_PREFIX.format(repository=spec.repository)
    found = []
    for release in releases:
        published = release.get("published_at")
        if release.get("draft") or release.get("prerelease") or not published:
            continue
        moment = datetime.strptime(published, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if moment.timestamp() > newest_allowed:
            continue
        assets = {asset["name"]: asset for asset in release.get("assets", [])
                  if asset.get("browser_download_url", "").startswith(prefix)}
        name = pick_asset(list(assets), spec.words, system, arch)
        if not name:
            continue
        checksums = [(algorithm, assets[name + suffix]["browser_download_url"])
                     for suffix, algorithm in _CHECKSUM_SUFFIXES.items() if name + suffix in assets]
        digest = assets[name].get("digest") or ""
        if digest.startswith("sha256:"):
            checksums.append(("sha256", digest.split(":", 1)[1]))
        if checksums:
            found.append(Candidate(release["tag_name"], name, assets[name]["browser_download_url"], tuple(checksums)))
    return found


def pinned_candidate(spec: EngineSpec) -> Candidate:
    system, arch = current_platform()
    key = f"{system}-{arch}"
    if key not in spec.pinned_sha512:
        raise InstallError(f"no {spec.name} download for {key}; pass --url to an archive")
    name = spec.pinned_asset.format(platform=key)
    url = _DOWNLOAD_PREFIX.format(repository=spec.repository) + f"{spec.pinned_version}/{name}"
    return Candidate(spec.pinned_version, name, url, (("sha512", spec.pinned_sha512[key]),))


def _download(url: str, partial: Path) -> None:
    """Continue the partial file with a Range request; retry a dropped connection."""
    last_error: Exception = OSError("no attempt")
    for attempt in range(_DOWNLOAD_ATTEMPTS):
        start = partial.stat().st_size if partial.exists() else 0
        request = _request(url, {"Range": f"bytes={start}-"} if start else None)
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
                raise InstallError(f"download failed: HTTP {error.code} for {url}")
            last_error = error
        except OSError as error:
            last_error = error
        print(f"[!] Download interrupted ({last_error}); retry {attempt + 1}/{_DOWNLOAD_ATTEMPTS}", flush=True)
        time.sleep(_RETRY_DELAY_SECONDS)
    raise InstallError(f"download failed: {last_error}. Run setup again to continue where it stopped")


def _verify(path: Path, candidate: Candidate) -> None:
    """Every published checksum of the file has to match"""
    for algorithm, expected in candidate.checksums:
        if expected.startswith("http"):
            with urllib.request.urlopen(_request(expected), timeout=_TIMEOUT_SECONDS) as response:
                expected = (response.read().decode("utf-8", "replace").split() or [""])[0]
        digest = hashlib.new(algorithm)
        with open(path, "rb") as source:
            for chunk in iter(lambda: source.read(_CHUNK_BYTES), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected.lower():
            path.unlink()
            raise ChecksumMismatch(candidate.name)


def _unpack(archive: Path, stage: Path, spec: EngineSpec) -> Path:
    """Unpack with the executable bits; the single top folder may be called anything"""
    try:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(stage)
            if os.name != "nt":  # zipfile drops the executable bits
                for entry in bundle.infolist():
                    mode = (entry.external_attr >> 16) & 0o777
                    if mode & 0o111:
                        os.chmod(os.path.join(stage, entry.filename), mode)
    except zipfile.BadZipFile:
        raise InstallError(f"{archive.name} is not a zip archive")
    tops = list(stage.iterdir())
    folder = tops[0] if len(tops) == 1 and tops[0].is_dir() else stage
    spec.prepare(folder)
    return folder


def _state_file(destination: Path, spec: EngineSpec) -> Path:
    return destination / f"{spec.name.lower()}-install.json"


def read_state(destination: Path, spec: EngineSpec) -> dict:
    """{'version': installed, 'failed': [versions whose sample failed]}"""
    try:
        return json.loads(_state_file(destination, spec).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(destination: Path, spec: EngineSpec, state: dict) -> None:
    _state_file(destination, spec).write_text(json.dumps(state), encoding="utf-8")


def launcher_path(folder: Path, spec: EngineSpec) -> Path:
    return folder / (f"{spec.launcher}.bat" if os.name == "nt" else spec.launcher)


def _fetch_and_unpack(candidate: Candidate, destination: Path, stage: Path, spec: EngineSpec) -> Path:
    partial = destination / f"{spec.name.lower()}-download-{hashlib.sha256(candidate.url.encode()).hexdigest()[:12]}.part"
    present = partial.stat().st_size if partial.exists() else 0
    free = shutil.disk_usage(destination).free
    if free + present < _REQUIRED_FREE_BYTES:
        raise InstallError(f"not enough free space in {destination}: {spec.name} needs "
                           f"{_REQUIRED_FREE_BYTES / 1e9:.1f} GB while installing, {free / 1e9:.1f} GB is free")
    print(f"[*] Downloading {spec.name} {candidate.version} (about 1.8 GB): {candidate.url}", flush=True)
    _download(candidate.url, partial)
    if candidate.checksums:
        _verify(partial, candidate)
    else:
        print(f"[!] Custom {spec.name} URL: the archive is not checked against a checksum", flush=True)
    try:
        return _unpack(partial, stage, spec)
    finally:
        partial.unlink(missing_ok=True)


def _place(folder: Path, destination: Path, spec: EngineSpec) -> None:
    target = destination / spec.folder
    if target.exists():
        shutil.rmtree(target)
    os.replace(folder, target)


def candidates_to_try(spec: EngineSpec, failed: List[str]) -> List[Candidate]:
    """Releases to try in order; the version tested by us is the last one"""
    pinned = pinned_candidate(spec)
    releases: List[Candidate] = []
    if spec.can_check():
        try:
            found = list_candidates(spec)
            releases = [c for c in found[:1 + FALLBACK_RELEASES] if c.version not in failed]
        except (OSError, ValueError) as error:  # offline or API limit: the tested version
            print(f"[!] Could not read the {spec.name} releases ({error}); using {spec.pinned_version}", flush=True)
    else:
        print(f"[!] The sample cannot run here; installing the tested {spec.name} {spec.pinned_version}", flush=True)
    return [c for c in releases if c.version != pinned.version] + [pinned]


def install(spec: EngineSpec, destination: Path, url: str = "") -> Path:
    """Install into <destination>/<folder> and return the launcher. A working install is kept."""
    launcher = launcher_path(destination / spec.folder, spec)
    if launcher.exists():
        return launcher
    destination.mkdir(parents=True, exist_ok=True)
    state = read_state(destination, spec)
    failed = state.get("failed", [])
    if url:
        candidates = [Candidate("custom", url.rsplit("/", 1)[-1], url, ())]
    else:
        candidates = candidates_to_try(spec, failed)
    for position, candidate in enumerate(candidates):
        is_last = position == len(candidates) - 1
        with tempfile.TemporaryDirectory(dir=destination) as stage_name:
            try:
                folder = _fetch_and_unpack(candidate, destination, Path(stage_name), spec)
            except InstallError as error:
                if is_last or not (isinstance(error, ChecksumMismatch) or "HTTP 4" in str(error)):
                    raise
                print(f"[!] {error}; trying the next version", flush=True)
                continue
            staged = launcher_path(folder, spec)
            reason = f"the archive has no {staged.name}" if not staged.exists() else None
            if reason is None and candidate.checksums and spec.can_check():
                reason = spec.check(staged)
            # The tested version is used even when the sample fails here: it is the last resort
            if reason and (not is_last or not staged.exists()):
                failed = failed + [candidate.version]
                _write_state(destination, spec, {**state, "failed": failed})
                print(f"[!] {spec.name} {candidate.version} failed its sample ({reason}); "
                      "trying the previous version", flush=True)
                continue
            if reason:
                print(f"[!] {spec.name} {candidate.version} failed its sample here ({reason})", flush=True)
            _place(folder, destination, spec)
        _write_state(destination, spec, {"version": candidate.version, "failed": failed})
        return launcher
    raise InstallError(f"no {spec.name} version could be installed")
