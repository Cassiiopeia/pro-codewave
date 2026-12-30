"""What the deep review may ask for. Each request says what came back, so a miss is never silent"""
from typing import Dict, List, Set, Tuple

from procodewave.secret_files import is_secret_path

from .library import Libraries
from .material import KINDS, Material

_MAXIMUM_REQUESTS = 6
_MAXIMUM_DEFINITIONS = 3
_MAXIMUM_NEIGHBORS = 4


def _repository(material: Material, request: str, shown: Set[str]) -> Tuple[str, str]:
    """(code or note, status)"""
    found = [f for f in material.find(request) if not is_secret_path(f.file)]
    if not found:
        return f'`{request}`: not found in the repository\n', 'not found'
    parts: List[str] = []
    status = 'received'
    if len(found) > 1:
        status = 'ambiguous'
        parts.append(f'`{request}` matches {len(found)} definitions: ' + ', '.join(f.id for f in found[:12])
                     + f'. Shown: the first {min(len(found), _MAXIMUM_DEFINITIONS)}; ask with Class.name or path.py:name\n')
    for function in found[:_MAXIMUM_DEFINITIONS]:
        if function.id in shown:
            parts.append(f'`{function.id}` is already shown above\n')
            continue
        block, is_cut = material.render(function, 'requested')
        status = 'cut' if is_cut and status == 'received' else status
        parts.append(block)
        for role, walk, side in (('caller', material.graph.callers_of, 'caller'),
                                 ('callee', material.graph.callees_of, 'callee')):
            for _, call in walk(function.id, 1)[:_MAXIMUM_NEIGHBORS]:
                neighbor = material.graph.functions.get(getattr(call, side))
                if neighbor and neighbor.id not in shown and not is_secret_path(neighbor.file):
                    parts.append(material.render(neighbor, f'{role} of {function.name}')[0])
    return ''.join(parts), status


def _by_kind(material: Material, kind: str, target: str, shown: Set[str]) -> Tuple[str, str]:
    """`caller:name`, `sibling:Class.name`, `outside:path` ...: one kind of related code"""
    if kind == 'outside':
        block = material.outside(target)
        return (block, 'received') if block else (f'`outside:{target}`: no changed line outside functions\n', 'not found')
    found = [f for f in material.find(target) if not is_secret_path(f.file)]
    if len(found) != 1:
        several = ', '.join(f.id for f in found[:12])
        return ((f'`{kind}:{target}` matches {len(found)} definitions, none shown: {several}\n', 'ambiguous') if found
                else (f'`{kind}:{target}`: `{target}` not found in the repository\n', 'not found'))
    if kind == 'before':
        return material.before(found[0]), 'received'
    related, note = material.of_kind(kind, found[0])
    parts: List[str] = []
    is_any_cut = False
    for function, role, focus in related[:_MAXIMUM_NEIGHBORS]:
        if function.id in shown:
            parts.append(f'`{function.id}` is already shown above ({role})\n')
            continue
        block, is_cut = material.render(function, role, focus)
        is_any_cut = is_any_cut or is_cut
        parts.append(block)
    if len(related) > _MAXIMUM_NEIGHBORS:
        parts.append(f'{len(related) - _MAXIMUM_NEIGHBORS} more not shown: '
                     + ', '.join(f.id for f, _, _ in related[_MAXIMUM_NEIGHBORS:][:12]) + '\n')
    status = ('cut' if is_any_cut else 'received') if related else 'not checked' if 'NOT CHECKED' in note else 'not found'
    return ''.join(parts) + note, status


def answer(material: Material, libraries: Libraries, requests: List[str],
           shown: Set[str]) -> Tuple[str, Dict[str, str]]:
    """`lib:package:name`, `kind:target` or a function name > (text for the model, request > status). `shown`: ids already sent"""
    parts: List[str] = []
    statuses: Dict[str, str] = {}
    for request in requests[:_MAXIMUM_REQUESTS]:
        if request.startswith('lib:'):
            _, _, rest = request.partition(':')
            package, _, name = rest.partition(':')
            if not libraries.paths:
                source, reason = '', 'not checked: library source is read for Python only'
            elif not name.strip():
                source, reason = '', 'ask as lib:package:name'
            else:
                source, reason = libraries.source(package, name.split()[0])
            parts.append(source or f'`{request}`: {reason}\n')
            statuses[request] = 'received' if source else 'not checked' if reason.startswith('not checked') else 'not found'
        else:
            kind, separator, target = request.partition(':')
            if separator and kind in KINDS and not target.startswith(':'):
                text, statuses[request] = _by_kind(material, kind, target, shown)
            else:
                text, statuses[request] = _repository(material, request, shown)
            parts.append(text)
    for request in requests[_MAXIMUM_REQUESTS:]:
        parts.append(f'`{request}`: not read, too many requests at once\n')
        statuses[request] = 'limit'
    return '\n'.join(parts), statuses
