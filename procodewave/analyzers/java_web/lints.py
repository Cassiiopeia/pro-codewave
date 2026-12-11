"""규칙 팩(rules.json) 기반 줄 단위 런타임·보안 검사"""
import json
import re
from pathlib import Path
from typing import List, Tuple

from procodewave.core.diffutil import parse_diff

RULE_PACK_PATH = Path(__file__).with_name('rules.json')
_COMMENT_PREFIXES = ('//', '/*', '*', '<%--', '<!--')


def load_rules(path: Path = RULE_PACK_PATH) -> List[dict]:
    return json.loads(path.read_text(encoding='utf-8'))['rules']


def _applies_to_file(rule: dict, file_path: str) -> bool:
    suffixes = rule.get('suffixes')
    if suffixes and not file_path.endswith(tuple(suffixes)):
        return False
    if rule.get('path_regex') and not re.search(rule['path_regex'], file_path):
        return False
    return not (rule.get('skip_path_regex') and re.search(rule['skip_path_regex'], file_path, re.I))


def _match(rule: dict, line: str, diff_text: str):
    if any(word in diff_text for word in rule.get('unless_diff_contains', [])):
        return None
    if rule.get('unless_regex') and re.search(rule['unless_regex'], line, re.I):
        return None
    return re.search(rule['pattern'], line, re.I if rule.get('is_case_insensitive') else 0)


def lint_runtime_and_security(diff_text: str) -> Tuple[List[dict], List[dict]]:
    rules = load_rules()
    runtime_warnings: List[dict] = []
    security_warnings: List[dict] = []
    for diff_file in parse_diff(diff_text):
        for number, text in diff_file.added:
            line = text.strip()
            if line.startswith(_COMMENT_PREFIXES):
                continue
            for rule in rules:
                if not _applies_to_file(rule, diff_file.path):
                    continue
                matched = _match(rule, line, diff_text)
                if not matched:
                    continue
                message = rule['message'].format(*matched.groups())
                location = f'{diff_file.path}:{number}'
                if rule['category'] == 'security':
                    security_warnings.append({'type': rule['type'], 'location': location, 'snippet': line[:140], 'message': message})
                else:
                    runtime_warnings.append({'type': rule['type'], 'code_snippet': f'{location} | {line[:120]}', 'message': message})
    return runtime_warnings, security_warnings
