"""Rebuild the pull request set from pool.json and its seed (git history only, no GitHub API).

    python bench/build_set.py --clones DIR --holdout FILE [--language python]

The tune half is written into the repository. The holdout half is written to --holdout, which
must stay outside the repository; only its SHA-256 is committed.
"""
import argparse
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gitio import clone, git  # noqa: E402

_ROOT = Path(__file__).resolve().parent
_PR_SUBJECT = (re.compile(r'^Merge pull request #(\d+) '), re.compile(r'\(#(\d+)\)\s*$'))
_FIX = re.compile(r'\b(fix|fixes|fixed|bug|crash|regression)\b', re.IGNORECASE)
_NOT_A_BUG = re.compile(r'\b(typo|docs?|documentation|ci|lint|typing|mypy|type hints?|test suite|flaky|bump|'
                        r'release|changelog|dependabot|pre-commit)\b', re.IGNORECASE)
# fixes that come from a library or interpreter version, told by the title or a dependency file
_LIBRARY = re.compile(r'\b(python ?3\.\d+|compat\w*|deprecat\w*|upgrade\w*|versions?|>=|removed in|django \d|'
                      r'sqlalchemy|pydantic|setuptools|importlib|asyncio)\b', re.IGNORECASE)
_DEPENDENCY_FILE = re.compile(r'(^|/)(pyproject\.toml|setup\.(py|cfg)|requirements[^/]*\.txt)$')
_SKIP = re.compile(r'\b(bump|release|changelog|dependabot|pre-commit)\b', re.IGNORECASE)
_TEST_PATH = re.compile(r'(^|/)(tests?|testing|docs?|examples?|benchmarks?)/|(^|/)(test_[^/]*|conftest|[^/]*_test)\.py$')
# Java and JavaScript/TypeScript layouts, kept apart so the Python sets rebuild unchanged
_OTHER_TEST_PATH = re.compile(r'(^|/)(__tests__|__mocks__|e2e|playground|fixtures|testFixtures|integrationTest|jmh)/|'
                              r'\.(test|spec|test-d|bench)\.[cm]?[jt]sx?$|(Test|Tests|IT|Benchmark)\.java$')
_GENERATED = re.compile(r'(^|/)(migrations|vendor|_vendor|third_party|build|dist|generated)/|_pb2\.py$|\.min\.js$|\.d\.ts$')
SOURCE_SUFFIXES = {'python': ('.py',), 'java': ('.java',),
                   'jsts': ('.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.svelte', '.vue')}


def is_test_path(path: str) -> bool:
    """Tests, documentation and examples"""
    return bool(_TEST_PATH.search(path) or (not path.endswith('.py') and _OTHER_TEST_PATH.search(path)))


def is_source(path: str, language: str = 'python') -> bool:
    return path.endswith(SOURCE_SUFFIXES[language]) and not is_test_path(path) and not _GENERATED.search(path)


def _numstat(repo: Path, base: str, head: str) -> List[tuple]:
    """(added, deleted, path) of a range; binary files are dropped"""
    rows = git(repo, 'diff', '--numstat', '--no-renames', base, head).splitlines()
    return [(int(a), int(d), p) for a, d, p in (r.split('\t', 2) for r in rows) if a != '-']


def pull_requests(repo: Path, tip: str, since: str) -> List[dict]:
    """Merged pull requests on the first-parent line of `tip`"""
    log = git(repo, 'log', tip, '--first-parent', '--since=' + since, '--format=%H%x00%P%x00%cs%x00%s%x00%b%x00')
    found = []
    # five NUL ended fields per commit; a message cannot hold a NUL, but it can hold any other byte
    fields = log.split('\x00')
    for start in range(0, len(fields) - 4, 5):
        sha, parents, date, subject, body = fields[start:start + 5]
        sha = sha.strip()
        match = next((m for m in (p.search(subject) for p in _PR_SUBJECT) if m), None)
        if not match or not parents:
            continue
        # a merge commit carries the pull request title in its body
        title = body.strip().split('\n')[0] if subject.startswith('Merge pull request') else subject
        found.append({'number': int(match.group(1)), 'commit': sha, 'parent': parents.split()[0],
                      'date': date, 'title': title})
    return found


def classify(repo: Path, pr: dict, limits: dict, language: str = 'python') -> Optional[str]:
    """'bugfix', 'ordinary', or None when the change does not qualify (title and size only)"""
    if _SKIP.search(pr['title']):
        return None
    rows = _numstat(repo, pr['parent'], pr['commit'])
    source = [r for r in rows if is_source(r[2], language)]
    lines = sum(a + d for a, d, _ in source)
    if not source or len(source) > limits['max_files'] or not 3 <= lines <= limits['max_lines']:
        return None
    if _FIX.search(pr['title']) and not _NOT_A_BUG.search(pr['title']):
        # a fix that also changes a test is far more likely to be a real, checkable bug
        has_test = any(is_test_path(p) and p.endswith(SOURCE_SUFFIXES[language]) for _, _, p in rows)
        deleted = sum(d for _, d, _ in source)
        return 'bugfix' if has_test and deleted and lines <= limits['max_fix_lines'] else None
    return 'ordinary'


def _removed_lines(repo: Path, pr: dict, language: str = 'python') -> Dict[str, List[int]]:
    """Line numbers, in the parent, that the fix removed or replaced"""
    removed: Dict[str, List[int]] = {}
    path = ''
    for line in git(repo, 'diff', '-U0', '--no-renames', pr['parent'], pr['commit']).splitlines():
        if line.startswith('--- '):
            path = line[6:] if line.startswith('--- a/') else ''
        elif line.startswith('@@') and is_source(path, language):
            start, _, count = line.split()[1].lstrip('-').partition(',')
            removed.setdefault(path, []).extend(range(int(start), int(start) + int(count or 1)))
    return removed


def tags_of(repo: Path, pr: dict, language: str = 'python') -> List[str]:
    """Which extra groups a bug fix can join (checked again by hand when its truth is written)"""
    paths = [p for _, _, p in _numstat(repo, pr['parent'], pr['commit'])]
    tags = []
    if sum(is_source(p, language) for p in paths) >= 2:
        tags.append('cross-file')
    if _LIBRARY.search(pr['title']) or any(_DEPENDENCY_FILE.search(p) for p in paths):
        tags.append('library')
    return tags


def review_target(repo: Path, pr: dict, limits: dict) -> dict:
    """What to review for a bug case: the change that introduced the bug, else the fix taken back"""
    blamed: Dict[str, int] = {}
    for path, lines in _removed_lines(repo, pr).items():
        ranges = [arg for n in lines for arg in ('-L', '{},{}'.format(n, n))]
        for row in git(repo, 'blame', '--porcelain', *ranges, pr['parent'], '--', path).splitlines():
            if re.match(r'^[0-9a-f]{40} \d+ \d+', row):
                blamed[row[:40]] = blamed.get(row[:40], 0) + 1
    if blamed:
        sha, count = max(sorted(blamed.items()), key=lambda kv: kv[1])
        parents = git(repo, 'log', '-1', '--format=%P', sha).split()
        if parents and count >= 0.6 * sum(blamed.values()):
            source = [r for r in _numstat(repo, parents[0], sha) if is_source(r[2])]
            if source and len(source) <= limits['max_files'] and \
                    sum(a + d for a, d, _ in source) <= limits['max_lines']:
                return {'mode': 'introducing', 'base': parents[0], 'head': sha}
    # reverse: review "fixed > before the fix", source files only
    return {'mode': 'reverse-fix', 'base': pr['commit'], 'head': pr['parent']}


def _sample(candidates: Dict[str, List[dict]], quota: int, min_recent: int, recent_from: str,
            rng: random.Random) -> List[dict]:
    """Round-robin over repositories: first recent ones up to min_recent, then any"""
    pools = {key: rng.sample(rows, len(rows)) for key, rows in sorted(candidates.items())}
    picked: List[dict] = []

    def take(want: int, is_wanted) -> None:
        while len(picked) < want:
            before = len(picked)
            for rows in pools.values():
                index = next((i for i, row in enumerate(rows) if is_wanted(row)), None)
                if index is not None and len(picked) < want:
                    picked.append(rows.pop(index))
            if len(picked) == before:
                return

    take(min_recent, lambda row: row['date'] >= recent_from)
    take(quota, lambda row: True)
    return picked


def _split(cases: List[dict], recent_from: str, rng: random.Random) -> None:
    """Halves are fixed here: balanced by kind and by recency"""
    groups: Dict[tuple, List[dict]] = {}
    for case in cases:
        groups.setdefault((case['kind'], case['group'], case['date'] >= recent_from), []).append(case)
    turn = 0
    for key in sorted(groups):
        for case in rng.sample(groups[key], len(groups[key])):
            case['half'] = 'tune' if turn % 2 == 0 else 'holdout'
            turn += 1


def build(config: dict, clones: Path, rejected: set, reverse_only: set) -> dict:
    rng = random.Random(config['seed'])
    repos = [r for tier in ('known', 'small')
             for r in rng.sample([x for x in config['pool'] if x['tier'] == tier], config['per_tier'])]
    candidates: Dict[str, Dict[str, List[dict]]] = {'bugfix': {}, 'ordinary': {}}
    for entry in repos:
        repo = clone(entry['owner'], entry['repo'], clones)
        key = '{}/{}'.format(entry['owner'], entry['repo'])
        rows = pull_requests(repo, entry['tip'], config['since'])
        for pr in rows:
            case_id = '{}-{}'.format(entry['repo'], pr['number'])
            kind = None if case_id in rejected else classify(repo, pr, config['limits'])
            if kind:
                candidates[kind].setdefault(key, []).append(
                    {'id': case_id, 'owner': entry['owner'], 'repo': entry['repo'], 'number': pr['number'],
                     'kind': kind, 'date': pr['date'], 'commit': pr['commit'], 'parent': pr['parent'],
                     'group': 'main', 'tags': tags_of(repo, pr) if kind == 'bugfix' else []})

    cases: List[dict] = []
    for kind in ('bugfix', 'ordinary'):
        quota = config[kind]
        cases += _sample(candidates[kind], quota, (quota + 1) // 2, config['recent_from'], rng)
    # extra groups on top of the random set, so that rarer kinds of bug are not left to chance
    taken = {c['id'] for c in cases}
    for tag, quota in config['extra'].items():
        rest = {key: [r for r in rows if tag in r['tags'] and r['id'] not in taken]
                for key, rows in candidates['bugfix'].items()}
        for case in _sample(rest, quota, 0, config['recent_from'], rng):
            case['group'] = 'extra-' + tag
            cases.append(case)
            taken.add(case['id'])
    for case in cases:
        if case['kind'] == 'bugfix':
            repo = clones / '{}__{}'.format(case['owner'], case['repo'])
            if case['id'] in reverse_only:
                case.update({'mode': 'reverse-fix', 'base': case['commit'], 'head': case['parent']})
            else:
                case.update(review_target(repo, case, config['limits']))
        else:
            case.update({'mode': 'merged', 'base': case['parent'], 'head': case['commit']})
        del case['parent']
    _split(cases, config['recent_from'], rng)
    return {'seed': config['seed'], 'repos': ['{}/{}'.format(r['owner'], r['repo']) for r in repos],
            'cases': sorted(cases, key=lambda c: (c['kind'], c['id']))}


def _dump(data: dict, path: Path) -> str:
    text = json.dumps(data, indent=1) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _ids(path: Path) -> set:
    """Case ids of a hand-kept list ({id: reason}); empty when the file is absent"""
    return set(json.loads(path.read_text(encoding='utf-8'))) if path.exists() else set()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--language', default='python')
    parser.add_argument('--clones', type=Path, required=True)
    parser.add_argument('--holdout', type=Path, required=True)
    args = parser.parse_args()
    if _ROOT.parent in args.holdout.resolve().parents:
        parser.error('--holdout must be outside the repository')
    folder = _ROOT / args.language
    config = json.loads((folder / 'pool.json').read_text(encoding='utf-8'))
    built = build(config, args.clones, _ids(folder / 'rejected.json'), _ids(folder / 'reverse-only.json'))
    halves = {half: {**built, 'cases': [c for c in built['cases'] if c['half'] == half]}
              for half in ('tune', 'holdout')}
    _dump(halves['tune'], folder / 'tune.json')
    digest = _dump(halves['holdout'], args.holdout)
    (folder / 'holdout.sha256').write_text(digest + '\n', encoding='utf-8')
    for half, data in halves.items():
        kinds = [c['kind'] for c in data['cases']]
        recent = sum(c['date'] >= config['recent_from'] for c in data['cases'])
        print('{}: bugfix {} ordinary {} recent {}'.format(half, kinds.count('bugfix'), kinds.count('ordinary'), recent))
    print('repositories:', ', '.join(built['repos']))
    print('holdout sha256:', digest)
    return 0


if __name__ == '__main__':
    sys.exit(main())
