"""Review harness (#182): the one-shot question, the same with code, one search per bug card > confirm each > report"""
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from procodewave.core.diffutil import filter_diff, parse_diff
from procodewave.llm_review import _split_diff_by_file, parse_blocks, question

from .deep import _confirm
from .judge import _CLEAN_KEYS, _DATA_RULE, _UNSAFE_TEXT, Session, _clean
from .units import Unit

_CARDS = Path(__file__).with_name('cards.json')
_SHIPPED = 'shipped'      # the one-shot question as released
_MATERIAL = 'material'    # the same question with the changed functions and related code added
SOURCES = frozenset((_SHIPPED, _MATERIAL, 'cards'))
_QUESTION_CHARS = 120_000  # diff of one one-shot question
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


def _parts_of(diff: str) -> List[str]:
    """Whole files, as many as one question takes; nothing is cut off"""
    parts: List[str] = []
    for _, chunk in _split_diff_by_file(diff):
        if not parts or len(parts[-1]) + len(chunk) > _QUESTION_CHARS:
            parts.append('')
        parts[-1] += chunk
    return parts


def _ask_question(session: Session, diff: str, related: str, report: str, meta: dict,
                  source: str) -> List[Dict[str, Any]]:
    system, user = question(diff, report, meta, max(_QUESTION_CHARS, len(diff)))
    if related:
        user += ('\n\n# Changed functions, before and after, with related code\n' + _DATA_RULE
                 + f'\n<data>\n{related.replace("</data>", "< /data>")}\n</data>')
    blocks = parse_blocks(session.ask_text(system, user, stage=source))
    return [{**block, 'hypothesis': block['text'], 'need': [], 'sources': [source]} for block in blocks]


def _search(session: Session, diff: str, units: List[Unit], cards: Dict[str, Dict[str, str]],
            sources: Set[str], report: str, meta: dict) -> List[Dict[str, Any]]:
    """Suspicions, each tagged with what raised it"""
    found: List[Dict[str, Any]] = []
    if _SHIPPED in sources:
        for part in _parts_of(diff):
            found += _ask_question(session, part, '', report, meta, _SHIPPED)
    for part, related in bundles(units, diff):
        if _MATERIAL in sources and related:
            found += _ask_question(session, part, related, report, meta, _MATERIAL)
        if 'cards' not in sources:
            continue
        material = _material(part, related)
        listed = '\n'.join(f"{card['id']}: {card['look_for']}" for card in cards.values())
        first = session.ask(material, f'{_CHANGES}\nCards:\n{listed}', _CHANGES_SCHEMA, stage='changes')
        noted = '\n'.join(first.get('changes') or [])
        for card in [c for c in dict.fromkeys(first.get('cards') or []) if c in cards]:
            answer = session.ask(material, f'{_SEARCH}\n\nBehaviour changes noted:\n{noted}\n\n'
                                 f'{_card_text(cards[card])}', _SEARCH_SCHEMA, stage='cards')
            found += [{**s, 'sources': [card]} for s in answer.get('suspicions') or []]
    return found


def _merge(session: Session, suspicions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One suspicion per defect, remembering every source that raised it"""
    if len(suspicions) < 2:
        return suspicions
    listed = '\n'.join(f"{i}: {s['file']}:{s['line']} {s['hypothesis']}" for i, s in enumerate(suspicions))
    groups = session.ask(_MERGE, f'<data>\n{listed}\n</data>', _MERGE_SCHEMA, stage='merge').get('groups') or []
    merged, seen = [], set()
    for group in groups:
        members = [i for i in dict.fromkeys(group) if 0 <= i < len(suspicions) and i not in seen]
        if not members:
            continue
        seen.update(members)
        # a finding of the one-shot question speaks for its group, and none of them is ever merged away
        asked = [i for i in members if 'text' in suspicions[i]]
        leaders = [i for i in asked if _SHIPPED in suspicions[i]['sources']] or asked[:1] or members[:1]
        for leader in leaders:
            merged.append({**suspicions[leader],
                           'sources': sorted({s for i in members for s in suspicions[i]['sources']}),
                           'need': list(dict.fromkeys(n for i in members for n in suspicions[i].get('need') or []))})
    return merged + [s for i, s in enumerate(suspicions) if i not in seen]


def review_change(session: Session, diff: str, units: List[Unit],
                  lookup: Callable[[List[str], Set[str]], Tuple[str, Dict[str, str]]],
                  report: str = '', meta: Optional[dict] = None,
                  sources: Set[str] = SOURCES) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(findings; notes about what was not looked at). A finding of the one-shot question is only dropped when a
    shown line refutes it; one of a card needs to be confirmed, or name an input and what should happen"""
    cards = load_cards()
    suspicions = _merge(session, _search(session, diff, units, cards, set(sources), report, meta or {}))
    suspicions.sort(key=lambda s: ('text' not in s, -len(s['sources'])))  # the question's own first
    notes = [f"AI review: not checked (limit of {_MAXIMUM_SUSPICIONS}): {s['file']}:{s['line']} {s['hypothesis'][:160]}"
             for s in suspicions[_MAXIMUM_SUSPICIONS:] if 'text' not in s]
    checked = [s for i, s in enumerate(suspicions) if i < _MAXIMUM_SUSPICIONS or 'text' in s]
    shown = {unit.id for unit in units}
    parts = bundles(units, diff)
    found: List[Dict[str, Any]] = []
    for suspicion in checked:
        is_asked = 'text' in suspicion
        if session.usage['input_tokens'] > _MAXIMUM_INPUT_TOKENS:
            verdict: Dict[str, Any] = {'verdict': 'unverified', 'unchecked': 'token limit reached before checking'}
        else:
            part, related = next((p for p in parts if suspicion['file'] and suspicion['file'] in p[0]), parts[0])
            conditions = '\n\n'.join(_card_text(cards[s]) for s in suspicion['sources'] if s in cards)
            verdict = _confirm(session, {**suspicion, 'card': conditions}, part, related,
                               lambda requests: lookup(requests, shown))
        session.log.append({**{k: suspicion.get(k) for k in ('file', 'line', 'hypothesis', 'need', 'sources')},
                            **{k: verdict.get(k) for k in ('verdict', 'refutation', 'refuting_line', 'unchecked',
                                                           'rounds', 'is_out_of_rounds', 'finding')}})
        if verdict['verdict'] == 'refuted':
            continue
        stated = verdict.get('finding') or {}
        is_concrete = bool(stated.get('failing_input') and stated.get('expected'))
        if not is_asked and verdict['verdict'] == 'unverified' and not is_concrete:
            continue  # nothing shown and no input to try: kept in the log only
        finding = {'file': suspicion['file'], 'line': suspicion['line'], 'sources': suspicion['sources']}
        if is_asked:
            finding.update(text=_UNSAFE_TEXT.sub('', suspicion['text'])[:900], severity='medium')
        else:
            finding.update({k: _clean(stated.get(k, '')) for k in _CLEAN_KEYS},
                           severity=stated.get('severity', 'low'))
            finding['file'] = stated.get('file') or suspicion['file']
            finding['line'] = stated.get('line') or suspicion['line']
            if verdict['verdict'] == 'unverified':
                finding['unchecked'] = _clean(verdict.get('unchecked') or 'not established')
        found.append(finding)
    return found, notes
