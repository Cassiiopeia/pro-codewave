"""Review harness (#182): behaviour changes > one search per bug card plus a free one > confirm each > report"""
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Set, Tuple

from procodewave.core.diffutil import filter_diff, parse_diff

from .deep import _confirm
from .judge import _CLEAN_KEYS, _DATA_RULE, Session, _clean
from .units import Unit

_CARDS = Path(__file__).with_name('cards.json')
_FREE = 'free'
_BUNDLE_CHARS = 60_000
_MAXIMUM_SUSPICIONS = 24
_MAXIMUM_INPUT_TOKENS = 3_000_000  # per change; what is left unchecked is reported, never dropped

_SYSTEM = ('You review one change for logic bugs it introduces. The code below is all you have; you cannot open files, '
           'but you may name code you need. ' + _DATA_RULE)
_CHANGES = ('For each changed function write what it did before and what it does now (return value, exceptions, order, '
            'state, defaults), only where they differ. Then list the ids of the bug cards that apply to this change.')
_SEARCH = ('List suspicions of a bug the change introduces: file, line, the concrete failure you suspect and in `need` '
           'the code to read to decide it (`name`, `Class.name`, `path.py:Class.name`, `lib:package:name`). A suspicion '
           'needs no proof yet. An empty list is a good answer.')
_MERGE = ('Some suspicions describe the same defect (one fix removes them all). Return the groups as lists of indexes; '
          'every index appears in exactly one group. Different defects stay in different groups.')

_STRINGS = {'type': 'array', 'items': {'type': 'string'}}
_CHANGES_SCHEMA = {'type': 'object', 'required': ['changes', 'cards'], 'properties': {'changes': _STRINGS, 'cards': _STRINGS}}
_SEARCH_SCHEMA = {'type': 'object', 'required': ['suspicions'], 'properties': {'suspicions': {'type': 'array', 'items': {
    'type': 'object', 'required': ['file', 'line', 'hypothesis', 'need'],
    'properties': {'file': {'type': 'string'}, 'line': {'type': 'integer'}, 'hypothesis': {'type': 'string'},
                   'need': _STRINGS}}}}}
_MERGE_SCHEMA = {'type': 'object', 'required': ['groups'], 'properties': {'groups': {
    'type': 'array', 'items': {'type': 'array', 'items': {'type': 'integer'}}}}}


def load_cards(path: Path = _CARDS) -> Dict[str, Dict[str, str]]:
    return {card['id']: card for card in json.loads(Path(path).read_text(encoding='utf-8'))['cards']}


def _card_text(card: Dict[str, str]) -> str:
    return (f"Card {card['id']}: {card['name']}\nLook for: {card['look_for']}\nRead before judging: {card['must_read']}\n"
            f"Real when: {card['real_when']}\nUsually not a bug when: {card['common_false']}\nShow it by: {card['show_by']}")


def bundles(units: List[Unit], diff: str) -> List[Tuple[str, str]]:
    """(diff part, unit texts) that together cover every changed file; nothing is cut off"""
    files = parse_diff(diff)
    groups: List[Tuple[Set[str], List[str]]] = []
    size = 0
    for unit in units:
        text = unit.render()
        if not groups or size + len(text) > _BUNDLE_CHARS:
            groups.append((set(), []))
            size = 0
        groups[-1][0].add(unit.file)
        groups[-1][1].append(text)
        size += len(text)
    covered = {path for paths, _ in groups for path in paths}
    rest = {f.path for f in files} - covered
    if rest:
        groups.append((rest, []))
    return [(filter_diff(files, paths), ''.join(texts)) for paths, texts in groups]


def _material(diff: str, related: str) -> str:
    body = f'# Diff\n{diff}\n\n# Changed functions, before and after, with related code\n{related}'
    return f'{_SYSTEM}\n<data>\n{body.replace("</data>", "< /data>")}\n</data>'


def _search(session: Session, diff: str, units: List[Unit], cards: Dict[str, Dict[str, str]],
            sources: Set[str]) -> Tuple[List[Dict[str, Any]], str]:
    """Suspicions of every bundle, each tagged with the card (or free search) that raised it"""
    found: List[Dict[str, Any]] = []
    changes: List[str] = []
    for part, related in bundles(units, diff):
        material = _material(part, related)
        listed = '\n'.join(f"{card['id']}: {card['look_for']}" for card in cards.values())
        first = session.ask(material, f'{_CHANGES}\nCards:\n{listed}', _CHANGES_SCHEMA)
        changes += first.get('changes') or []
        chosen = [c for c in dict.fromkeys(first.get('cards') or []) if c in cards]
        asks = [(c, _card_text(cards[c])) for c in chosen] if 'cards' in sources else []
        if _FREE in sources:
            asks.append((_FREE, 'Look for any behaviour that no longer matches what it should do.'))
        noted = '\n'.join(first.get('changes') or [])
        for source, focus in asks:
            answer = session.ask(material, f'{_SEARCH}\n\nBehaviour changes noted:\n{noted}\n\n{focus}', _SEARCH_SCHEMA)
            found += [{**s, 'sources': [source]} for s in answer.get('suspicions') or []]
    return found, '\n'.join(changes)


def _merge(session: Session, suspicions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One suspicion per defect, remembering every source that raised it"""
    if len(suspicions) < 2:
        return suspicions
    listed = '\n'.join(f"{i}: {s['file']}:{s['line']} {s['hypothesis']}" for i, s in enumerate(suspicions))
    groups = session.ask(_MERGE, f'<data>\n{listed}\n</data>', _MERGE_SCHEMA).get('groups') or []
    merged, seen = [], set()
    for group in groups:
        members = [i for i in group if 0 <= i < len(suspicions) and i not in seen]
        if not members:
            continue
        seen.update(members)
        first = suspicions[members[0]]
        merged.append({**first, 'sources': sorted({s for i in members for s in suspicions[i]['sources']}),
                       'need': list(dict.fromkeys(n for i in members for n in suspicions[i].get('need') or []))})
    return merged + [s for i, s in enumerate(suspicions) if i not in seen]


def review_change(session: Session, diff: str, units: List[Unit],
                  lookup: Callable[[List[str], Set[str]], Tuple[str, Dict[str, str]]],
                  sources: Set[str] = frozenset(('cards', _FREE))) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(findings: confirmed, and unverified ones marked `unchecked`; notes about what was not looked at)"""
    cards = load_cards()
    suspicions, _ = _search(session, diff, units, cards, set(sources))
    suspicions = _merge(session, suspicions)
    suspicions.sort(key=lambda s: -len(s['sources']))  # raised by more searches first
    notes = [f"AI review: not checked (limit of {_MAXIMUM_SUSPICIONS}): {s['file']}:{s['line']} {s['hypothesis'][:160]}"
             for s in suspicions[_MAXIMUM_SUSPICIONS:]]
    shown = {unit.id for unit in units}
    parts = bundles(units, diff)
    found: List[Dict[str, Any]] = []
    for suspicion in suspicions[:_MAXIMUM_SUSPICIONS]:
        if session.usage['input_tokens'] > _MAXIMUM_INPUT_TOKENS:
            notes.append(f"AI review: not checked (token limit): {suspicion['file']}:{suspicion['line']}")
            continue
        part, related = next((p for p in parts if suspicion['file'] in p[0]), parts[0])
        conditions = '\n\n'.join(_card_text(cards[s]) for s in suspicion['sources'] if s in cards)
        verdict = _confirm(session, {**suspicion, 'card': conditions}, part, related,
                           lambda requests: lookup(requests, shown))
        session.log.append({**{k: suspicion.get(k) for k in ('file', 'line', 'hypothesis', 'need', 'sources')},
                            **{k: verdict.get(k) for k in ('verdict', 'refutation', 'refuting_line', 'unchecked',
                                                           'rounds', 'is_out_of_rounds')}})
        if verdict['verdict'] == 'refuted':
            continue
        finding = verdict.get('finding') or {'file': suspicion['file'], 'line': suspicion['line'], 'expected': '',
                                             'failing_input': suspicion['hypothesis'], 'actual': '', 'severity': 'low'}
        finding = {**finding, **{k: _clean(finding.get(k, '')) for k in _CLEAN_KEYS}, 'sources': suspicion['sources']}
        if verdict['verdict'] == 'unverified':
            finding['unchecked'] = _clean(verdict.get('unchecked') or 'not established')
        found.append(finding)
    return found, notes
