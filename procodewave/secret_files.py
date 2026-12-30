"""Files that usually hold secrets are never sent to an LLM"""
import re
from typing import List, Set, Tuple

from procodewave.core.lines import split_lines

_SECRET_PATH = re.compile(
    r'(?:^|/)(?:\.env(?:\.[^/]*)?|\.npmrc|\.pypirc|\.netrc|\.htpasswd|id_(?:rsa|dsa|ecdsa|ed25519)|'
    r'(?:credentials|service[-_]?account|secrets?)[^/]*\.(?:json|ya?ml|toml|properties|ini|txt)|[^/]*\.tfvars|'
    r'[^/]*\.(?:env|pem|key|p12|pfx|jks|keystore|ppk))$', re.I)
_MINIMUM_SECRET_LENGTH = 6


def is_secret_path(path: str) -> bool:
    return bool(_SECRET_PATH.search(path.replace('\\', '/')))


def _secret_path_in_header(header: str) -> str:
    """`diff --git X Y` > the secret path, or ''. Works with any prefix setting (a/ b/, none, i/ w/)"""
    rest = header[len('diff --git '):]
    for candidate in [rest] + rest.split():
        path = candidate.strip('"')
        if is_secret_path(path):
            return path.split()[-1]
    return ''


def _split_secret_chunks(diff_text: str) -> Tuple[str, List[str], Set[str]]:
    """diff > (diff without secret files, their paths, values found on their lines)"""
    kept: List[str] = []
    paths: List[str] = []
    values: Set[str] = set()
    is_secret = False
    for line in split_lines(diff_text, keepends=True):
        if line.startswith('diff --git '):
            secret_path = _secret_path_in_header(line.rstrip('\r\n'))
            is_secret = bool(secret_path)
            if is_secret:
                paths.append(secret_path)
        if not is_secret:
            kept.append(line)
        elif line[:1] in '+- ' and not line.startswith(('+++', '---')):
            content = line[1:].strip()
            values.add(content)
            values.add(re.split(r'[=:]', content, maxsplit=1)[-1].strip().strip('"\''))
    return ''.join(kept), paths, {v for v in values if len(v) >= _MINIMUM_SECRET_LENGTH}


def withhold_secret_files(diff_text: str, report_md: str) -> Tuple[str, str, List[str]]:
    """(diff, static report) safe to send, plus the withheld paths. The report may quote the same lines"""
    safe_diff, paths, values = _split_secret_chunks(diff_text)
    for value in sorted(values, key=len, reverse=True):
        report_md = report_md.replace(value, '****')
    return safe_diff, report_md, paths
