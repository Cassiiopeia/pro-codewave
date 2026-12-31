"""Answers a model's READ / FIND / LIST requests from the reviewed commit, masked and capped.

Nothing is written to disk and no path reaches the file system: a request is only a key into the files already loaded"""
import re
from pathlib import Path
from typing import List, NamedTuple, Optional, Set, Tuple

from procodewave.core.lines import split_lines
from procodewave.core.redact import Redactor
from procodewave.llm_read import ReadingUnavailable, contents
from procodewave.i18n import t

_MAXIMUM_TOTAL_BYTES = 200_000_000  # loaded into memory
_MAXIMUM_REQUESTS = 12              # per round
_MAXIMUM_READ_LINES = 400           # per READ
_MAXIMUM_ROUND_CHARS = 60_000
_MAXIMUM_TOTAL_CHARS = 300_000      # of one review
_MAXIMUM_MATCHES = 40
_MAXIMUM_ENTRIES = 200
_MAXIMUM_LINE_CHARS = 300
_MINIMUM_WORD = 2
_REQUEST = re.compile(r'^\s*(READ|FIND|LIST|DONE)\b[ \t]*(.*?)\s*$')
# `path 10-80`, `path:10-80`, `path:10`; more digits than a line number can have are not a range
_RANGE = re.compile(r'^(.*?)(?:[ \t]+|:)(\d{1,7})(?:-(\d{1,7}))?$')


class Request(NamedTuple):
    verb: str
    argument: str


def parse_requests(text: str) -> Tuple[List[Request], List[str]]:
    """(requests, lines that are neither a request nor empty)"""
    requests: List[Request] = []
    unknown: List[str] = []
    for line in split_lines(text or ''):
        match = _REQUEST.match(line.strip().strip('`'))
        if match:
            requests.append(Request(match.group(1), match.group(2).strip('`')))
        elif line.strip() and not line.strip().startswith('```'):
            unknown.append(line.strip())
    return requests, unknown


def _shown(line: str) -> str:
    """A long line says that it was cut, so that its end is not taken for the end of the code"""
    if len(line) <= _MAXIMUM_LINE_CHARS:
        return line
    return f'{line[:_MAXIMUM_LINE_CHARS]} (line cut: {len(line) - _MAXIMUM_LINE_CHARS} more characters)'


class CodeReader:
    def __init__(self, repo_root: Path, source: str, redactor: Redactor):
        """`source`: a commit, `llm_read.STAGED` or `llm_read.WORKING`"""
        files, total = {}, 0
        for path, data in contents(Path(repo_root), source):
            if b'\0' in data[:8000]:
                continue
            total += len(data)
            if total > _MAXIMUM_TOTAL_BYTES:
                raise ReadingUnavailable(t('the repository is too large to copy'))
            files[path] = data.decode('utf-8', 'replace')
            redactor.learn(files[path])  # everything first: a value set in one file is often repeated in another
        self._files = files
        self._redactor = redactor
        self._cleaned: dict = {}
        self._sent_chars = 0
        self.read_paths: Set[str] = set()
        self.is_full = False

    def _lines(self, path: str) -> List[str]:
        if path not in self._cleaned:
            self._cleaned[path] = split_lines(self._redactor.clean(self._files[path]))
        return self._cleaned[path]

    def answer(self, requests: List[Request]) -> str:
        """The text sent back to the model; says what was left out"""
        parts: List[str] = []
        used = 0
        for number, request in enumerate(requests):
            budget = min(_MAXIMUM_ROUND_CHARS - used, _MAXIMUM_TOTAL_CHARS - self._sent_chars)
            if number >= _MAXIMUM_REQUESTS or budget <= 0:
                self.is_full = self._sent_chars >= _MAXIMUM_TOTAL_CHARS
                parts.append(f'(not answered, over the limit: {len(requests) - number} request(s) from '
                             f'`{request.verb} {request.argument}`)')
                break
            part = self._one(request)
            if len(part) > budget:
                part = part[:budget] + '\n(cut at the size limit)'
            used += len(part)
            self._sent_chars += len(part)
            parts.append(part)
        return '\n\n'.join(parts).replace('</data>', '< /data>')

    def _one(self, request: Request) -> str:
        if request.verb == 'READ':
            return self._read(request.argument)
        if request.verb == 'FIND':
            return self._find(request.argument)
        if request.verb == 'LIST':
            return self._list(request.argument)
        return ''

    def _path_of(self, text: str) -> str:
        """The name as the repository has it; `./x` and backslashes are read as x when only that exists"""
        path = text.strip().strip('"\'')
        if path in self._files:
            return path
        other = path.replace('\\', '/')
        while other.startswith('./'):
            other = other[2:]
        return other if other in self._files else path

    def _read(self, argument: str) -> str:
        match = _RANGE.match(argument)
        if self._path_of(argument) in self._files or not match:  # a file with exactly this name comes first
            path, start, end = self._path_of(argument), 1, None
        else:
            path, start, end = self._path_of(match.group(1)), int(match.group(2)), match.group(3)
        if path not in self._files:
            return f'READ {path}: no such file (paths are relative to the repository; use LIST or FIND)'
        lines = self._lines(path)
        start = max(1, start)
        if start > len(lines) or (end and int(end) < start):
            return f'READ {argument}: no lines in this range; {path} has {len(lines)} lines'
        last = min(len(lines), int(end) if end else start + _MAXIMUM_READ_LINES - 1, start + _MAXIMUM_READ_LINES - 1)
        self.read_paths.add(path)
        body = '\n'.join(f'{n} {_shown(lines[n - 1])}' for n in range(start, last + 1))
        more = f'\n({len(lines) - last} more lines)' if last < len(lines) else ''
        return f'READ {path} {start}-{last}:\n{body}{more}'

    def _under(self, folder: str) -> Optional[str]:
        folder = folder.strip().strip('"\'').strip('/')
        return '' if folder in ('', '.') else folder + '/'

    def _find(self, argument: str) -> str:
        """Literal text, optionally inside a folder given as the last word"""
        word, folder = argument, ''
        head, _, tail = argument.rpartition(' ')
        if head and any(path.startswith(tail.strip('/') + '/') for path in self._files):
            word, folder = head, tail
        word = word.strip()
        if len(word) > 1 and word[0] == word[-1] and word[0] in '"\'':
            word = word[1:-1]
        if len(word) < _MINIMUM_WORD:
            return f'FIND {argument}: the text is too short'
        prefix, found, total = self._under(folder), [], 0
        for path in sorted(self._files):
            if not path.startswith(prefix) or word not in self._files[path]:
                continue
            for number, line in enumerate(self._lines(path), 1):
                if word in line:
                    total += 1
                    if len(found) < _MAXIMUM_MATCHES:
                        found.append(f'{path}:{number} {_shown(line.strip())}')
        more = f'\n({total - len(found)} more matches: name a folder or a longer text)' if total > len(found) else ''
        return f'FIND {argument}:\n' + ('\n'.join(found) + more if found else 'no match')

    def _list(self, argument: str) -> str:
        prefix = self._under(argument)
        entries = sorted({path[len(prefix):].split('/')[0] + ('/' if '/' in path[len(prefix):] else '')
                          for path in self._files if path.startswith(prefix)})
        if not entries:
            return f'LIST {argument}: no such folder'
        more = f'\n({len(entries) - _MAXIMUM_ENTRIES} more)' if len(entries) > _MAXIMUM_ENTRIES else ''
        return f'LIST {argument or "."}:\n' + '\n'.join(entries[:_MAXIMUM_ENTRIES]) + more
