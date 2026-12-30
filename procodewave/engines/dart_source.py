"""Dart source text: blank out comments and strings, then list the places that look like calls"""
import re
from typing import Iterator, List, Tuple

# followed by "(" but never a call of a repository function
_KEYWORDS = frozenset((
    'if for while switch catch return assert await yield throw new const super this else do in is as '
    'on when case late final var void Function required covariant sync async get set operator').split())

_CALL = re.compile(r'(?<![\w$@])([A-Za-z_$][\w$]*)\s*(?:<[\w\s,.<>?]*>)?\s*\(')
_TOKEN = re.compile(r'//|/\*|r?\'\'\'|r?"""|r?\'|r?"')


def _skip_block_comment(text: str, start: int) -> int:
    """Block comments nest in Dart"""
    depth, index = 0, start
    while index < len(text):
        if text.startswith('/*', index):
            depth, index = depth + 1, index + 2
        elif text.startswith('*/', index):
            depth, index = depth - 1, index + 2
            if not depth:
                return index
        else:
            index += 1
    return index


def mask(text: str) -> str:
    """Same length and line breaks, with comments and string contents blanked (code in ${...} stays)"""
    out = list(text)

    def blank(start: int, end: int) -> None:
        for i in range(start, min(end, len(out))):
            if out[i] != '\n':
                out[i] = ' '

    def code(index: int, closing_brace: bool) -> int:
        depth = 0
        while index < len(text):
            if closing_brace and text[index] == '}' and not depth:
                return index
            depth += {'{': 1, '}': -1}.get(text[index], 0)
            token = _TOKEN.match(text, index)
            if not token:
                index += 1
            elif token[0] == '//':
                end = text.find('\n', index)
                end = len(text) if end < 0 else end
                blank(index, end)
                index = end
            elif token[0] == '/*':
                end = _skip_block_comment(text, index)
                blank(index, end)
                index = end
            else:
                index = string(token.end(), token[0])
        return index

    def string(index: int, opener: str) -> int:
        is_raw = opener.startswith('r')
        quote = opener[1:] if is_raw else opener
        start = index
        while index < len(text):
            if text.startswith(quote, index):
                blank(start, index)
                return index + len(quote)
            if len(quote) == 1 and text[index] == '\n':
                break  # unterminated: leave the rest as code
            if not is_raw and text[index] == '\\':
                index += 2
            elif not is_raw and text.startswith('${', index):
                blank(start, index)
                index = code(index + 2, True) + 1
                start = index
            else:
                index += 1
        blank(start, index)
        return index

    code(0, False)
    return ''.join(out)


def utf16_column(line: str, column: int) -> int:
    """Python string index > LSP position (UTF-16 units)"""
    return len(line[:column].encode('utf-16-le')) // 2


def index_of(line: str, utf16: int) -> int:
    """LSP position > Python string index"""
    return len(line.encode('utf-16-le')[:utf16 * 2].decode('utf-16-le', errors='ignore'))


def is_code(masked_line: str, column: int) -> bool:
    """False inside a comment or string (the server also reports `[name]` references in doc comments)"""
    index = index_of(masked_line, column)
    return index < len(masked_line) and not masked_line[index].isspace()


def is_super_call(masked_line: str, column: int) -> bool:
    return masked_line[:index_of(masked_line, column)].rstrip().endswith('super.')


def is_on_this(masked_line: str, column: int) -> bool:
    """`x()` or `this.x()`: the method runs on the object of the enclosing class"""
    before = masked_line[:index_of(masked_line, column)].rstrip()
    return not before.endswith('.') or before.endswith('this.')


def call_sites(masked_lines: List[str]) -> Iterator[Tuple[int, int, str]]:
    """(line, LSP column, name) of every `name(` in masked source; lines start at 0"""
    for number, line in enumerate(masked_lines):
        for match in _CALL.finditer(line):
            if match[1] not in _KEYWORDS:
                yield number, utf16_column(line, match.start()), match[1]
