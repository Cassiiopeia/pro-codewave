"""Deep review in two stages: suspect widely > confirm each suspicion on its own code > one finding per cause"""
import json
from typing import Any, Callable, Dict, List

from .judge import _CLEAN_KEYS, _DATA_RULE, _FINDING, _clean, _wrap, Session

_SUSPECT = (
    'You look for logic bugs a change may introduce. List suspicions widely (at most 8); each will be checked '
    'separately, so a suspicion does not need proof yet. Go through: every behaviour the change claims (comments, '
    'docstrings, new cleanup or error handling) - does it really happen on every path, including inside the called '
    'code; every removed or changed line (guard, argument, option, setting, default) - what did it protect; '
    'resource leaks, hangs, repeated work and lost errors count as bugs; code that uses a changed function by passing '
    'it as a value; behaviour that depends on a library - do not assume it, ask to read it. In `need` list what must '
    'be read to decide: a function name, `uses:name` for places that mention a name, or `lib:package:name` for library '
    'source. ' + _DATA_RULE)
_CONFIRM = (
    'Decide one suspicion from the code. First write in `refutation` the strongest argument that it is wrong. `holds` '
    'is true only when you traced the failing path step by step through code you were shown (library behaviour must be '
    'read, not assumed) and the change introduced it. If code is missing, set `holds` false and list it in `need` '
    '(function name, `uses:name`, `lib:package:name`). Refuting takes the same evidence as confirming: if your refutation '
    'rests on code you were not shown, or on which implementation or setting is in use, ask for it first. When the path relies on "one of N possible targets", say which. '
    + _DATA_RULE)
_MERGE = ('Group findings that have the same root cause (fixing one place fixes all). Return for each group the index '
          'of the clearest finding.')

_NEED = {'type': 'array', 'items': {'type': 'string'}}
_SUSPECT_SCHEMA = {'type': 'object', 'required': ['suspicions'], 'properties': {'suspicions': {'type': 'array', 'items': {
    'type': 'object', 'required': ['file', 'line', 'hypothesis', 'need'],
    'properties': {'file': {'type': 'string'}, 'line': {'type': 'integer'}, 'hypothesis': {'type': 'string'},
                   'need': _NEED}}}}}
_CONFIRM_SCHEMA = {'type': 'object', 'required': ['refutation', 'holds', 'need'], 'properties': {
    'refutation': {'type': 'string'}, 'holds': {'type': 'boolean'}, 'need': _NEED, 'finding': _FINDING}}
_MERGE_SCHEMA = {'type': 'object', 'required': ['keep'], 'properties': {'keep': {'type': 'array', 'items': {'type': 'integer'}}}}

_MAXIMUM_SUSPICIONS = 8
_MAXIMUM_ASKS = 3                 # reads for one suspicion
_MAXIMUM_EXTRA_CHARS = 60_000     # code added for one suspicion
_MAXIMUM_INPUT_TOKENS = 600_000   # per change


def find_bugs_deeply(session: Session, diff: str, material: str,
                     fetch: Callable[[List[str]], str]) -> List[Dict[str, Any]]:
    suspicions = session.ask(_SUSPECT, _wrap(diff, material), _SUSPECT_SCHEMA).get('suspicions') or []
    confirmed: List[Dict[str, Any]] = []
    for suspicion in suspicions[:_MAXIMUM_SUSPICIONS]:
        if session.usage['input_tokens'] > _MAXIMUM_INPUT_TOKENS:
            break
        stated = json.dumps({k: suspicion.get(k) for k in ('file', 'line', 'hypothesis')}, ensure_ascii=False)
        asked, extra = list(suspicion.get('need') or []), ''
        for round_number in range(_MAXIMUM_ASKS):
            extra = (extra + '\n' + fetch(asked))[:_MAXIMUM_EXTRA_CHARS] if asked else extra
            verdict = session.ask(_CONFIRM, f'Suspicion: {stated}\n{_wrap(diff, material + extra)}', _CONFIRM_SCHEMA)
            asked = verdict.get('need') or []
            if verdict.get('holds') or not asked:
                break
        finding = verdict.get('finding')
        session.log.append({**{k: suspicion.get(k) for k in ('file', 'line', 'hypothesis', 'need')},
                            'holds': verdict.get('holds'), 'refutation': verdict.get('refutation')})
        if verdict.get('holds') is True and finding:
            confirmed.append({**finding, **{k: _clean(finding.get(k, '')) for k in _CLEAN_KEYS}})
    if len(confirmed) > 1:
        listed = '\n'.join(f'{i}: {json.dumps(f, ensure_ascii=False)}' for i, f in enumerate(confirmed))
        keep = session.ask(_MERGE, f'<data>\n{listed}\n</data>', _MERGE_SCHEMA).get('keep') or []
        confirmed = [confirmed[i] for i in sorted(set(keep)) if 0 <= i < len(confirmed)] or confirmed
    return confirmed
