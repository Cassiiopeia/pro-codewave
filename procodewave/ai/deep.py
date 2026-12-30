"""Deep review in two stages: suspect widely > confirm each suspicion on its own code > one finding per cause"""
import json
from typing import Any, Callable, Dict, List, Tuple

from .judge import _CLEAN_KEYS, _DATA_RULE, _FINDING, _clean, _wrap, Session

_SUSPECT = (
    'You look for logic bugs a change may introduce. List suspicions widely (at most 8); each will be checked '
    'separately, so a suspicion does not need proof yet. In `need` list what must be read to decide: a function name, '
    'or `lib:package:name` for library source. ' + _DATA_RULE)
_CONFIRM = (
    'Decide one suspicion from the code. First write in `refutation` the strongest argument that it is wrong. Then one '
    'of three: "confirmed" - you traced the failing path step by step through code you were shown and the change '
    'introduced it (library behaviour must be read, not assumed); "refuted" - a specific line of the shown code makes '
    'the failure impossible, copied exactly into `refuting_line`; "unverified" - anything else, including missing code. '
    'Missing code is never a refutation. When unverified, list what to read in `need` (`name`, `Class.name`, '
    '`path.py:Class.name` or `lib:package:name`; `lib:cpython:name` for the standard library), say in `unchecked` what '
    'is still not established, and describe the suspected failure in `finding`. When the path relies on "one of N '
    'possible targets", say which. ' + _DATA_RULE)
_MERGE = ('Group findings that have the same root cause (fixing one place fixes all). Return for each group the index '
          'of the clearest finding.')

_NEED = {'type': 'array', 'items': {'type': 'string'}}
_SUSPECT_SCHEMA = {'type': 'object', 'required': ['suspicions'], 'properties': {'suspicions': {'type': 'array', 'items': {
    'type': 'object', 'required': ['file', 'line', 'hypothesis', 'need'],
    'properties': {'file': {'type': 'string'}, 'line': {'type': 'integer'}, 'hypothesis': {'type': 'string'},
                   'need': _NEED}}}}}
_CONFIRM_SCHEMA = {'type': 'object', 'required': ['refutation', 'verdict', 'need'], 'properties': {
    'refutation': {'type': 'string'}, 'verdict': {'type': 'string', 'enum': ['confirmed', 'refuted', 'unverified']},
    'refuting_line': {'type': 'string'}, 'unchecked': {'type': 'string'}, 'need': _NEED, 'finding': _FINDING}}
_MERGE_SCHEMA = {'type': 'object', 'required': ['keep'], 'properties': {'keep': {'type': 'array', 'items': {'type': 'integer'}}}}

_MAXIMUM_SUSPICIONS = 8
_MINIMUM_QUOTE = 8                 # characters; shorter quotes such as `return` prove nothing
_MAXIMUM_ASKS = 4                 # reads for one suspicion
_MAXIMUM_EXTRA_CHARS = 100_000    # code added for one suspicion
_MAXIMUM_INPUT_TOKENS = 900_000   # per change


def _is_shown(line: str, code: str) -> bool:
    """The quoted line really is in what the model was given"""
    quoted = ' '.join(line.split())
    return len(quoted) >= _MINIMUM_QUOTE and quoted in ' '.join(code.split())


def _confirm(session: Session, suspicion: Dict[str, Any], diff: str, material: str,
             fetch: Callable[[List[str]], Tuple[str, Dict[str, str]]]) -> Dict[str, Any]:
    """Read until confirmed or refuted by a shown line; otherwise unverified"""
    stated = json.dumps({k: suspicion.get(k) for k in ('file', 'line', 'hypothesis')}, ensure_ascii=False)
    card = f"\n{suspicion['card']}" if suspicion.get('card') else ''
    shared = _wrap(diff, material)  # identical for every suspicion of one change: read from the prompt cache
    asked, extra, rounds = list(suspicion.get('need') or []), '', []
    for _ in range(_MAXIMUM_ASKS):
        added, statuses = fetch(asked) if asked else ('', {})
        extra += '\n' + added
        is_capped = len(extra) > _MAXIMUM_EXTRA_CHARS
        if is_capped:
            extra = extra[:_MAXIMUM_EXTRA_CHARS] + '\n(size limit reached: the rest was not included)'
        rounds.append({'asked': asked, 'results': statuses, 'chars': len(added), 'is_capped': is_capped})
        asked_for = f'<data>\n{extra.replace("</data>", "< /data>")}\n</data>' if extra.strip() else ''
        verdict = session.ask(f'{_CONFIRM}\n{shared}', f'Suspicion: {stated}{card}\n{asked_for}', _CONFIRM_SCHEMA,
                              stage='confirm')
        outcome = verdict.get('verdict', 'unverified')
        if outcome == 'refuted' and not _is_shown(verdict.get('refuting_line') or '', diff + material + extra):
            outcome = 'unverified'
        asked = [n for n in verdict.get('need') or [] if not any(n in r['asked'] for r in rounds)]
        if outcome != 'unverified' or not asked:
            break
    is_out_of_rounds = outcome == 'unverified' and bool(asked) and len(rounds) == _MAXIMUM_ASKS
    return {**verdict, 'verdict': outcome, 'rounds': rounds, 'is_out_of_rounds': is_out_of_rounds}


def confirm_suspicions(session: Session, suspicions: List[Dict[str, Any]], diff: str, material: str,
                       fetch: Callable[[List[str]], Tuple[str, Dict[str, str]]]) -> List[Dict[str, Any]]:
    """Confirmed findings (one per cause) and unverified ones, marked with what was not established"""
    confirmed: List[Dict[str, Any]] = []
    unverified: List[Dict[str, Any]] = []
    for suspicion in suspicions[:_MAXIMUM_SUSPICIONS]:
        if session.usage['input_tokens'] > _MAXIMUM_INPUT_TOKENS:
            verdict: Dict[str, Any] = {'verdict': 'unverified', 'unchecked': 'token limit reached before checking'}
        else:
            verdict = _confirm(session, suspicion, diff, material, fetch)
        session.log.append({**{k: suspicion.get(k) for k in ('file', 'line', 'hypothesis', 'need')},
                            **{k: verdict.get(k) for k in ('verdict', 'refutation', 'refuting_line', 'unchecked', 'rounds', 'is_out_of_rounds')}})
        finding = verdict.get('finding') or {'file': suspicion.get('file'), 'line': suspicion.get('line'),
                                             'failing_input': suspicion.get('hypothesis'), 'expected': '', 'actual': '',
                                             'severity': 'low'}
        finding = {**finding, **{k: _clean(finding.get(k, '')) for k in _CLEAN_KEYS}}
        if verdict['verdict'] == 'confirmed':
            confirmed.append(finding)
        elif verdict['verdict'] == 'unverified':
            unverified.append({**finding, 'unchecked': _clean(verdict.get('unchecked') or 'not established')})
    if len(confirmed) > 1:
        listed = '\n'.join(f'{i}: {json.dumps(f, ensure_ascii=False)}' for i, f in enumerate(confirmed))
        keep = session.ask(_MERGE, f'<data>\n{listed}\n</data>', _MERGE_SCHEMA).get('keep') or []
        confirmed = [confirmed[i] for i in sorted(set(keep)) if 0 <= i < len(confirmed)] or confirmed
    return confirmed + unverified


def find_bugs_deeply(session: Session, diff: str, material: str,
                     fetch: Callable[[List[str]], Tuple[str, Dict[str, str]]]) -> List[Dict[str, Any]]:
    suspicions = session.ask(_SUSPECT, _wrap(diff, material), _SUSPECT_SCHEMA).get('suspicions') or []
    return confirm_suspicions(session, suspicions, diff, material, fetch)
