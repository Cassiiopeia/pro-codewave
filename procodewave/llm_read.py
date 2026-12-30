"""Let claude read the reviewed code itself (#182): a masked copy of the tracked files, read-only tools, nothing else"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from procodewave.core.redact import Redactor, mask_patterns
from procodewave.core.trust import is_outside_repository, safe_which
from procodewave.i18n import t
from procodewave.llm_cli import (CLI_TIMEOUT_SECONDS, _claude_environment, _claude_settings_file,
                                 used_effort, used_model)
from procodewave.secret_files import is_secret_path

STAGED = ':staged'
WORKING = ':working'
CHANGE_FILE = 'PROCODEWAVE_CHANGE.diff'  # the whole change, for the part cut off the question
_MAXIMUM_FILE_BYTES = 1_000_000
_MAXIMUM_COPY_BYTES = 500_000_000
_REGULAR_MODES = ('100644', '100755')
# --safe-mode came with this version; the reading isolation was checked with 2.1.358
_MINIMUM_CLAUDE_VERSION = (2, 1, 169)
_TOOLS = 'Read,Grep,Glob'
# URLs and absolute paths (POSIX, Windows, UNC) of an error message do not belong in a report; `/login` stays
_PLACES = re.compile(r'(?i)\b[a-z]+://\S+|(?<![\w.])(?:~|[a-z]:|\\\\)?[\\/][^\s\'"<>:\\/]+[\\/][^\s\'"<>:]*')


class ReadingUnavailable(RuntimeError):
    """The review goes on without reading code; the message says why"""


def is_checked_system() -> bool:
    """The folder boundary of claude was not checked on Windows yet"""
    return os.name != 'nt'


def _failure(message: str) -> ReadingUnavailable:
    """Why claude ended, without secret values, paths or URLs"""
    shown = ' '.join(_PLACES.sub('<path>', mask_patterns(message or '')).split())[:200]
    reason = t('claude ended with an error (a login that needs your settings, or a usage limit)')
    return ReadingUnavailable(f'{reason}: {shown}' if shown else reason)


def _git(repo_root: Path, *args: str, data: bytes = b'') -> bytes:
    done = subprocess.run(['git', '-C', str(repo_root), '-c', 'core.fsmonitor=false', *args], input=data,
                          capture_output=True)
    if done.returncode != 0:
        raise ReadingUnavailable(t('git could not list the files'))
    return done.stdout


def _is_wanted(path: str) -> bool:
    """A relative name that stays inside the copy and is not a secret file"""
    parts = path.split('/')
    return not (any(part in ('', '.', '..') or part.lower() == '.git' for part in parts)
                or '\\' in path or ':' in path or is_secret_path(path))


def _listed(repo_root: Path, source: str) -> List[Tuple[str, str]]:
    """(path, blob) of the regular files of a commit or of the index; links and submodules are left out"""
    if source == STAGED:
        entries = _git(repo_root, 'ls-files', '-s', '-z')
    else:
        entries = _git(repo_root, 'ls-tree', '-r', '-z', '--end-of-options', source)
    found = []
    for entry in entries.split(b'\0'):
        if not entry:
            continue
        info, _, name = entry.partition(b'\t')
        fields = info.decode().split()
        path = name.decode('utf-8', 'surrogateescape')
        if fields[0] in _REGULAR_MODES and _is_wanted(path):
            found.append((path, fields[1] if source == STAGED else fields[2]))
    return found


def _contents(repo_root: Path, source: str) -> Iterator[Tuple[str, bytes]]:
    if source == WORKING:
        names = _git(repo_root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard')
        for name in names.split(b'\0'):
            path = name.decode('utf-8', 'surrogateescape')
            file = repo_root / path
            if (path and _is_wanted(path) and not file.is_symlink() and file.is_file()
                    and not is_outside_repository(file, repo_root) and file.stat().st_size <= _MAXIMUM_FILE_BYTES):
                yield path, file.read_bytes()
        return
    listed = _listed(repo_root, source)
    if not listed:
        return
    # raw objects: no filters or text conversion of the repository run
    sizes = _git(repo_root, 'cat-file', '--batch-check=%(objectsize)', data=''.join(b + '\n' for _, b in listed).encode())
    small = [(path, blob) for (path, blob), size in zip(listed, sizes.split()) if int(size) <= _MAXIMUM_FILE_BYTES]
    output = _git(repo_root, 'cat-file', '--batch', data=''.join(b + '\n' for _, b in small).encode())
    position = 0
    for path, _ in small:
        end = output.index(b'\n', position)
        size = int(output[position:end].split()[2])
        yield path, output[end + 1:end + 1 + size]
        position = end + size + 2


def write_copy(repo_root: Path, source: str, destination: Path, redactor: Redactor) -> Dict[str, int]:
    """The text files of a commit, the index or the working tree with secret values masked. {'files', 'bytes'}"""
    texts: List[Tuple[str, str]] = []
    total = 0
    for path, data in _contents(Path(repo_root), source):
        if b'\0' in data[:8000]:
            continue
        total += len(data)
        if total > _MAXIMUM_COPY_BYTES:
            raise ReadingUnavailable(t('the repository is too large to copy'))
        text = data.decode('utf-8', 'surrogateescape')
        redactor.learn(text)  # everything first: a value set in one file is often repeated in another
        texts.append((path, text))
    written = 0
    for path, text in texts:
        target = destination / path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(redactor.clean(text).encode('utf-8', 'surrogateescape'))
            written += 1
        except OSError:  # a name this system cannot hold
            continue
    return {'files': written, 'bytes': total}


def _claude(repo_root: Optional[Path]) -> str:
    executable = safe_which('claude', repo_root)  # never a program that came with the reviewed repository
    if not executable:
        raise ReadingUnavailable(t('claude CLI not found'))
    done = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=60)
    version = re.search(r'(\d+)\.(\d+)\.(\d+)', done.stdout or '')
    if not version or tuple(map(int, version.groups())) < _MINIMUM_CLAUDE_VERSION:
        raise ReadingUnavailable(t('this claude version is too old to keep reading inside a folder'))
    return executable


def _answer_of(output: str, folder: Path) -> Tuple[str, int]:
    """stream-json lines > (answer, number of different files of the copy that were read)"""
    root = folder.resolve()
    asked, failed, answer, error = {}, set(), None, ''
    for line in output.split('\n'):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get('message') if isinstance(event.get('message'), dict) else {}
        for block in message.get('content') if isinstance(message.get('content'), list) else []:
            if block.get('type') == 'tool_use' and block.get('name') == 'Read':
                asked[block.get('id')] = str((block.get('input') or {}).get('file_path', ''))
            elif block.get('type') == 'tool_result' and block.get('is_error'):
                failed.add(block.get('tool_use_id'))
        if event.get('type') == 'result':
            if event.get('is_error'):
                error = str(event.get('result') or event.get('subtype') or '')
            else:
                answer = event.get('result')
    if not answer:
        raise _failure(error)
    read = {(root / path).resolve() for key, path in asked.items() if key not in failed and path}
    return answer, sum(1 for path in read if root in path.parents and path.name != CHANGE_FILE)


def ask_reading(model: str, effort: str, prompt: str, folder: Path,
                repo_root: Optional[Path] = None) -> Tuple[str, int]:
    """One review by claude with Read, Grep and Glob inside `folder` only. (answer, files read)"""
    executable = _claude(repo_root)
    effort = used_effort('claude-cli', effort)
    model = used_model('claude-cli', model)
    with tempfile.TemporaryDirectory(prefix='procodewave-llm-') as settings_folder:
        # no settings files at all: an allow rule of the user would open other folders to the tools
        args = [executable, '-p', '--safe-mode', '--strict-mcp-config', '--no-session-persistence',
                '--tools', _TOOLS, '--setting-sources', '', '--permission-mode', 'default',
                '--output-format', 'stream-json', '--verbose', '--effort', effort,
                '--settings', _claude_settings_file(settings_folder, effort)]
        if model:
            args += ['--model', model]
        try:
            done = subprocess.run(args, input=prompt, cwd=str(folder), capture_output=True, text=True,
                                  env={**os.environ, **_claude_environment(effort)}, encoding='utf-8',
                                  errors='replace', timeout=CLI_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise ReadingUnavailable(t('claude did not answer in time'))
    if done.returncode != 0 and '"type":"result"' not in done.stdout.replace(' ', ''):
        raise _failure(done.stderr)
    return _answer_of(done.stdout, folder)
