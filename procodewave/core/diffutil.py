"""Unified-diff helpers shared by the pipeline and analyzers (stdlib only)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Set, Tuple

from procodewave.core.lines import split_lines

_HEADER_RE = re.compile(r'^diff --git a/(.*) b/(.*)$')
_HUNK_RE = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@')


@dataclass
class DiffFile:
    path: str
    is_deleted: bool = False
    text: str = ''
    added: List[Tuple[int, str]] = field(default_factory=list)  # (new line number, text)


def parse_diff(diff_text: str) -> List[DiffFile]:
    files: List[DiffFile] = []
    cur: Optional[DiffFile] = None
    buf: List[str] = []
    in_hunk = False
    new_no = 0

    def flush() -> None:
        if cur is not None:
            cur.text = '\n'.join(buf) + '\n'
            files.append(cur)

    for raw in (diff_text or '').split('\n'):
        line = raw[:-1] if raw.endswith('\r') else raw
        m = _HEADER_RE.match(line)
        if m:
            flush()
            cur = DiffFile(path=m.group(2))
            buf = [raw]
            in_hunk = False
            continue
        if cur is None:
            continue
        buf.append(raw)
        if not in_hunk:
            if line.startswith('+++ '):
                tgt = line[4:].strip()
                if tgt == '/dev/null':
                    cur.is_deleted = True
                elif tgt.startswith('b/'):
                    cur.path = tgt[2:]
                continue
            h = _HUNK_RE.match(line)
            if h:
                in_hunk = True
                new_no = int(h.group(1))
            continue
        h = _HUNK_RE.match(line)
        if h:
            new_no = int(h.group(1))
        elif line.startswith('+'):
            cur.added.append((new_no, line[1:]))
            new_no += 1
        elif line.startswith('-') or line.startswith('\\'):
            pass
        else:
            new_no += 1
    flush()
    return files


def filter_diff(files: Iterable[DiffFile], keep: Set[str]) -> str:
    return ''.join(f.text for f in files if f.path in keep)


def locate_added(files: Iterable[DiffFile], snippet: str, path: str = '') -> Tuple[str, int]:
    """First added line containing `snippet` (optionally limited to `path`)."""
    want = next((s.strip() for s in split_lines(snippet or '') if s.strip()), '')
    if not want:
        return '', 0
    for f in files:
        if path and f.path != path:
            continue
        for no, text in f.added:
            if want in text:
                return f.path, no
    return '', 0


def glob_to_regex(pattern: str) -> 're.Pattern[str]':
    pat = pattern.replace('\\', '/')
    if pat.startswith('./'):
        pat = pat[2:]
    if '/' not in pat:
        pat = '**/' + pat
    out = ''
    i = 0
    while i < len(pat):
        c = pat[i]
        if pat.startswith('**/', i):
            out += '(?:.*/)?'
            i += 3
            continue
        if pat.startswith('**', i):
            out += '.*'
            i += 2
            continue
        if c == '*':
            out += '[^/]*'
        elif c == '?':
            out += '[^/]'
        else:
            out += re.escape(c)
        i += 1
    return re.compile('^' + out + '$')


def make_excluder(patterns: Iterable[str]):
    regs = [glob_to_regex(p) for p in patterns if p]
    return lambda path: any(r.match(path.replace('\\', '/')) for r in regs)
