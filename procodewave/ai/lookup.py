"""What the deep review may ask for: a repository function, the places that use a name, or library source"""
import re
from pathlib import Path
from typing import List

from procodewave.repository_files import iter_repository_files

from .library import Libraries
from .material import Material, is_test_file

_MAXIMUM_USES = 5
_USE_CONTEXT_LINES = 8


def uses_of(material: Material, name: str) -> str:
    """Lines that mention the name (a function passed as a value is not a call). Text match, not confirmed calls"""
    expression = re.compile(rf'\b{re.escape(name)}\b')
    definition = re.compile(rf'^\s*(?:async\s+)?(?:def|class)\s+{re.escape(name)}\b|^\s*(?:from|import)\b')
    blocks: List[str] = []
    for file in iter_repository_files(material.repo_root, ('.py',)):
        relative = file.relative_to(material.repo_root).as_posix()
        if is_test_file(relative):
            continue
        lines = file.read_text(encoding='utf-8', errors='ignore').splitlines()
        for number, line in enumerate(lines):
            if expression.search(line) and not definition.search(line):
                start = max(0, number - _USE_CONTEXT_LINES)
                around = '\n'.join(f'{start + i + 1:5} {x}' for i, x in enumerate(lines[start:number + _USE_CONTEXT_LINES]))
                blocks.append(f'### use of {name} (text match): {relative}:{number + 1}\n{around}\n')
                break
        if len(blocks) >= _MAXIMUM_USES:
            break
    return '\n'.join(blocks)


def answer(material: Material, libraries: Libraries, requests: List[str]) -> str:
    """`lib:package:name`, `uses:name` or a function name > the code for each"""
    parts: List[str] = []
    for request in requests[:6]:
        kind, _, rest = request.partition(':')
        if kind == 'lib':
            package, _, name = rest.partition(':')
            parts.append(libraries.source(package, name.split('.')[-1]))
        elif kind == 'uses':
            parts.append(uses_of(material, rest.split('.')[-1]))
        else:
            before = len(material.parts)
            for function in material.find(request):
                material.add_function(function, 'requested')
                material.add_neighbors(function, 1)
            parts.append('\n'.join(material.parts[before:]))
    return '\n'.join(p for p in parts if p)
