"""Lines as git and the compilers count them"""
from typing import List


def split_lines(text: str, keepends: bool = False) -> List[str]:
    """Only '\\n' ends a line. `str.splitlines` also breaks at form feed, \\x85 or U+2028, which shifts every
    line number after it. Without `keepends` the '\\r' of a '\\r\\n' is dropped as well"""
    parts = text.split('\n')
    last = parts.pop()
    if keepends:
        lines = [part + '\n' for part in parts]
    else:
        lines = [part[:-1] if part.endswith('\r') else part for part in parts]
        last = last[:-1] if last.endswith('\r') else last
    return lines + [last] if last else lines
