"""규칙 팩(rules.json) 기반 줄 단위 런타임·보안 검사"""
import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

from procodewave.core.diffutil import parse_diff
from procodewave.git_ops import read_repo_lines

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
    # 파일을 읽을 수 없으면 검사 유지 (미탐 방지)
    return not required or not file_lines or any(re.search(required, line) for line in file_lines)


def _active_rules(rules: List[dict], diff_text: str) -> List[dict]:
    """diff 전체 조건은 한 번만 확인 (줄마다 확인하면 큰 diff 에서 급격히 느려짐)"""
    return [rule for rule in rules
            if not any(word in diff_text for word in rule.get('unless_diff_contains', []))]


def _match(rule: dict, line: str):
    if rule.get('unless_regex') and re.search(rule['unless_regex'], line, re.I):
        return None
    return re.search(rule['pattern'], line, re.I if rule.get('is_case_insensitive') else 0)


def lint_runtime_and_security(diff_text: str, repo_root: Optional[Path] = None,
                              commit_hash: Optional[str] = None) -> Tuple[List[dict], List[dict]]:
    rules = _active_rules(load_rules(), diff_text)
    runtime_warnings: List[dict] = []
    security_warnings: List[dict] = []
    for diff_file in parse_diff(diff_text):
        file_lines = read_repo_lines(repo_root, diff_file.path, commit_hash) if repo_root else None
        file_rules = [rule for rule in rules
                      if _applies_to_file(rule, diff_file.path) and _has_required_content(rule, file_lines)]
        for number, text in diff_file.added:
            line = text.strip()
            if line.startswith(_COMMENT_PREFIXES):
                continue
            for rule in file_rules:
                matched = _match(rule, line)
                if not matched:
                    continue
                message = rule['message'].format(*matched.groups())
                location = f'{diff_file.path}:{number}'
                if rule['category'] == 'security':
                    security_warnings.append({'type': rule['type'], 'location': location, 'snippet': line[:140], 'message': message})
                else:
                    runtime_warnings.append({'type': rule['type'], 'code_snippet': f'{location} | {line[:120]}', 'message': message})
    return runtime_warnings, security_warnings
