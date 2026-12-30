"""C and C++ text as the rules read it: comments and string contents blanked, lines counted as the compiler counts"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from procodewave.core.lines import split_lines

_BLANKED = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.DOTALL)


def _blank(found: re.Match) -> str:
    text = found.group(0)
    if text[0] in '"\'':
        return text[0] + ' ' * (len(text) - 2) + text[-1]
    return re.sub(r'[^\n]', ' ', text)


@dataclass
class Statement:
    text: str
    line: int
    depth: int          # braces around it, the function body itself is 1
    is_guarded: bool    # follows `if (..)`, `else`, a loop or a label on the same or the previous line


_CONTROL = re.compile(r'^\s*(?:(?:else\s+)?if\b|else\b|for\b|while\b|do\b|switch\b|case\b|default\b|\w+\s*:(?!:))')


class Source:
    def __init__(self, root: Path):
        self._root = root
        self._raw: Dict[str, List[str]] = {}
        self._code: Dict[str, List[str]] = {}

    def raw(self, file: str) -> List[str]:
        if file not in self._raw:
            path = self._root / file
            text = path.read_bytes().decode('utf-8', errors='replace') if path.is_file() else ''
            self._raw[file] = split_lines(text)
        return self._raw[file]

    def code(self, file: str) -> List[str]:
        if file not in self._code:
            self._code[file] = _BLANKED.sub(_blank, '\n'.join(self.raw(file))).split('\n')
        return self._code[file]

    def statements(self, file: str, first: int, last: int) -> List[Statement]:
        """Body of the function on lines first..last > statements in order. A preprocessor line is its own statement"""
        found: List[Statement] = []
        depth, parens, buffer, start = 0, 0, '', 0
        was_control = False

        def close() -> None:
            nonlocal buffer, was_control
            text = buffer.strip()
            if text and depth >= 1:
                found.append(Statement(text, start, depth, was_control or bool(_CONTROL.match(text))))
            was_control = False
            buffer = ''

        for number, line in enumerate(self.code(file)[first - 1:last], first):
            if line.lstrip().startswith('#'):
                close()
                found.append(Statement(line.strip(), number, max(depth, 1), False))
                continue
            for char in line:
                if not buffer.strip():
                    start = number
                if char == '(':
                    parens += 1
                elif char == ')':
                    parens -= 1
                if char == '{' and parens <= 0:
                    if buffer.strip():
                        close()
                    depth += 1
                    was_control = False
                elif char == '}' and parens <= 0:
                    close()
                    depth -= 1
                    found.append(Statement('}', number, depth, False))
                elif char == ';' and parens <= 0:
                    buffer += ';'
                    close()
                else:
                    buffer += char
            buffer += ' '
        close()
        return found


def parameter_names(source: Source, file: str, first: int, last: int) -> List[str]:
    """Names in the header's parameter list, '' where a name cannot be told"""
    header = ' '.join(source.code(file)[first - 1:last]).split('{')[0]
    opened = header.find('(')
    if opened < 0:
        return []
    names = []
    for part in arguments(header, opened):
        found = re.search(r'([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$', part.split('=')[0])
        names.append(found.group(1) if found and ' ' in part.strip().replace('*', ' ') else '')
    return names


def arguments(text: str, opened: int) -> List[str]:
    """Top level arguments of the parenthesis at `opened`"""
    depth, current, found = 0, '', []
    for char in text[opened:]:
        if char in '([{':
            depth += 1
            if depth == 1:
                continue
        elif char in ')]}':
            depth -= 1
            if depth == 0:
                break
        elif char == ',' and depth == 1:
            found.append(current.strip())
            current = ''
            continue
        current += char
    if current.strip():
        found.append(current.strip())
    return found


def calls_in(statement: str) -> Iterator[Tuple[str, List[str]]]:
    for match in re.finditer(r'\b([A-Za-z_]\w*)\s*\(', statement):
        yield match.group(1), arguments(statement, match.end() - 1)
