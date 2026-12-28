"""Line-level runtime and security checks from the rule pack (rules.json)"""
import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

from procodewave.core.diffutil import parse_diff
from procodewave.repository_files import read_repository_lines
from procodewave.i18n import t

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


def _has_required_content(rule: dict, file_lines: Optional[List[str]]) -> bool:
    required = rule.get('file_must_contain')
    # keep the check when the file cannot be read (avoid misses)
    return not required or not file_lines or any(re.search(required, line) for line in file_lines)


def _match(rule: dict, line: str, diff_text: str):
    if any(word in diff_text for word in rule.get('unless_diff_contains', [])):
        return None
    if rule.get('unless_regex') and re.search(rule['unless_regex'], line, re.I):
        return None
    return re.search(rule['pattern'], line, re.I if rule.get('is_case_insensitive') else 0)


def lint_runtime_and_security(diff_text: str, repo_root: Optional[Path] = None,
                              commit_hash: Optional[str] = None) -> Tuple[List[dict], List[dict]]:
    rules = load_rules()
    runtime_warnings: List[dict] = []
    security_warnings: List[dict] = []
    for diff_file in parse_diff(diff_text):
        file_lines = read_repository_lines(repo_root, diff_file.path, commit_hash) if repo_root else None
        file_rules = [rule for rule in rules
                      if _applies_to_file(rule, diff_file.path) and _has_required_content(rule, file_lines)]
        for number, text in diff_file.added:
            line = text.strip()
            if line.startswith(_COMMENT_PREFIXES):
                continue
            for rule in file_rules:
                matched = _match(rule, line, diff_text)
                if not matched:
                    continue
                message = t(rule['message']).format(*matched.groups())
                location = f'{diff_file.path}:{number}'
                if rule['category'] == 'security':
                    security_warnings.append({'type': rule['type'], 'location': location, 'snippet': line[:140], 'message': message})
                else:
                    runtime_warnings.append({'type': rule['type'], 'code_snippet': f'{location} | {line[:120]}', 'message': message})
    return runtime_warnings, security_warnings
