"""What the deep review may ask for: a repository function or library source"""
from typing import List

from .library import Libraries
from .material import Material

def answer(material: Material, libraries: Libraries, requests: List[str]) -> str:
    """`lib:package:name` or a function name > the code for each"""
    parts: List[str] = []
    for request in requests[:6]:
        kind, _, rest = request.partition(':')
        if kind == 'lib':
            package, _, name = rest.partition(':')
            parts.append(libraries.source(package, name.split('.')[-1]))
        else:
            before = len(material.parts)
            for function in material.find(request):
                material.add_function(function, 'requested')
                material.add_neighbors(function, 1)
            parts.append('\n'.join(material.parts[before:]))
    return '\n'.join(p for p in parts if p)
