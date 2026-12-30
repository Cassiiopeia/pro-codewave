"""Kotlin source outline without a compiler: comments and strings blanked, blocks matched by braces"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

_SKIPPED = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'|//[^\n]*|/\*[\s\S]*?\*/')
_DECLARATION = re.compile(r'\b(class|interface|object|fun)\b')
_ANNOTATION = re.compile(r'@([A-Za-z_][\w.]*)')
# blocks that run where they are written: control flow and scope functions
_IN_PLACE = re.compile(r'(?:\b(?:if|else|when|try|catch|finally|for|while|do)\b|->|'
                       r'\b(?:let|run|apply|also|use|forEach)\s*$|\b(?:with|repeat|synchronized)\s*\([^)]*\)\s*$)')
# what may follow a type name before its body: constructor parameters and supertypes, no statement
_TYPE_TAIL = re.compile(r'^[\s\w.,:?*@]*$')
_FUNCTION_TAIL = re.compile(r'^\s*(?::\s*[\w.?*\s,]+)?(?:where\b[^=]*)?$')


@dataclass
class Block:
    kind: str                   # class | object | fun | lambda
    name: str
    start: int                  # offset of '{'
    end: int                    # offset of '}'
    header: str                 # masked text that opens the block
    supertypes: List[str] = field(default_factory=list)
    annotations: List[str] = field(default_factory=list)


def mask(text: str) -> str:
    """Same length and line breaks, so offsets stay valid"""
    def blank(match: 're.Match[str]') -> str:
        found = match.group(0)
        inner = re.sub(r'[^\n]', ' ', found)
        if found[0] in '"\'':
            return found[0] + inner[1:-1] + found[0]
        return inner
    return _SKIPPED.sub(blank, text)


def strip_groups(text: str) -> str:
    """Remove (...) and <...> groups, innermost first"""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r'\([^()]*\)|<[^<>()]*>', ' ', text)
    return text


def _after_parameters(text: str) -> Optional[str]:
    """Text after the first balanced (...) group"""
    depth = 0
    for index, char in enumerate(text):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0:
                return text[index + 1:]
    return None


def _describe(header: str) -> Tuple[str, str, List[str]]:
    """Header > (kind, name, supertypes); a header that is not a declaration opens a lambda or statement"""
    for match in reversed(list(_DECLARATION.finditer(header))):
        keyword, rest = match.group(1), header[match.end():]
        if keyword == 'fun':
            if header[:match.start()].rstrip().endswith('.'):
                continue
            tail = _after_parameters(rest)
            if tail is None:
                continue
            name = re.search(r'([A-Za-z_]\w*)\s*$', rest[:rest.index('(')])
            is_expression_body = tail.lstrip().startswith('=') or bool(re.match(r'\s*:[\w.<>?,\s]+=', tail))
            if name and (is_expression_body or _FUNCTION_TAIL.match(strip_groups(tail))):
                return 'fun', name.group(1), []
            continue
        flat = strip_groups(rest)
        if header[:match.start()].rstrip().endswith((':', '.')) or not _TYPE_TAIL.match(flat):
            continue
        head, _, supers = flat.partition(':')
        name = re.match(r'\s*([A-Za-z_]\w*)', head)
        supertypes = [part.strip().split('.')[-1].split()[0] for part in supers.split(',') if part.strip()]
        kind = 'object' if keyword == 'object' else 'class'
        return kind, name.group(1) if name else '', supertypes
    return 'lambda', '', []


def runs_in_place(header: str) -> bool:
    """False for any other lambda: it may run later or on another thread"""
    return bool(_IN_PLACE.search(header.strip().split('\n')[-1]))


class Source:
    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self.text = text
        self.code = mask(text)
        package = re.search(r'^\s*package\s+([\w.]+)', self.code, re.M)
        self.package = package.group(1) if package else ''
        self.blocks = self._parse()

    def _parse(self) -> List[Block]:
        blocks: List[Block] = []
        opened: List[Block] = []
        boundary = 0
        for match in re.finditer(r'[{};]', self.code):
            position, char = match.start(), match.group(0)
            if char == '{':
                header = self.code[boundary:position]
                kind, name, supertypes = _describe(header)
                block = Block(kind, name, position, len(self.code), header, supertypes,
                              [a.split('.')[-1] for a in _ANNOTATION.findall(header)])
                blocks.append(block)
                opened.append(block)
            elif char == '}' and opened:
                opened.pop().end = position
            boundary = position + 1
        return blocks

    def line_of(self, offset: int) -> int:
        return self.code.count('\n', 0, offset) + 1

    def line_text(self, line: int) -> str:
        lines = self.text.split('\n')
        return lines[line - 1].strip()[:200] if 0 < line <= len(lines) else ''

    def around(self, offset: int) -> List[Block]:
        """Blocks containing the offset, outermost first"""
        return [b for b in self.blocks if b.start < offset < b.end]

    def body(self, block: Block) -> str:
        return self.code[block.start + 1:block.end]

    def function_at(self, offset: int) -> Optional[Block]:
        return next((b for b in reversed(self.around(offset)) if b.kind == 'fun'), None)
