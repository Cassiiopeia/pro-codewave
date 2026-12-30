"""Facts of the TypeScript engine > findings. Hook dependencies and other same-file mistakes are left to ESLint"""
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Set

from procodewave.i18n import N_

_TEST_PATH = re.compile(r'(?:^|/)(?:tests?|__tests__|__mocks__|e2e)/|\.(?:test|spec|stories)\.')


@dataclass(frozen=True)
class Rule:
    rule_id: str
    severity: str
    category: str
    message: str
    option: str = ''  # off unless this analyzer option is true


RULES = {
    'async-result-tested': Rule(
        'javascript.async-result-as-condition', 'high', 'defect',
        N_('`{name}` is async ({target}), so this condition tests a Promise and is always true. Add `await`')),
    'catch-cannot-catch': Rule(
        'javascript.catch-misses-async-error', 'medium', 'defect',
        N_('`{name}` is async ({target}) and is not awaited, so the `catch` around it never sees its error. Add `await`')),
    'html-from-request': Rule(
        'javascript.request-value-as-html', 'high', 'security',
        N_('A value from the request or URL is written as HTML by `{name}` ({target}, parameter `{parameter}`). '
           'Escape or sanitize it'),
        option='html_from_request'),
}


def select(facts: List[Dict[str, Any]], added: Dict[str, Set[int]], options: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A rule that is on, outside tests, placed on the changed line: the call, or the declaration it calls"""
    chosen = []
    for fact in facts:
        rule = RULES.get(fact['kind'])
        if not rule or (rule.option and not options.get(rule.option)) or _TEST_PATH.search(fact['file']):
            continue
        places = [(fact['file'], fact['line']), (fact['target_file'], fact['target_line'])]
        changed = next((place for place in places if place[1] in added.get(place[0], set())), None)
        if changed:
            chosen.append({**fact, 'rule': rule, 'at': changed, 'call': f"{fact['file']}:{fact['line']}"})
    return chosen
