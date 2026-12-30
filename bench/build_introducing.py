"""Bug cases reviewed as the pull request that really introduced the bug.

    python bench/build_introducing.py candidates --clones DIR --out FILE
    python bench/build_introducing.py assemble --candidates FILE --review FILE --holdout FILE

`candidates` blames the lines each later fix removed and keeps the merged pull request that wrote them.
A person then reads every candidate in order and records it in the review file, before any run:
    {"<id>": {"accept": true, "file": ..., "function": ..., "failing_input": ..., "scope": ...}}
    {"<id>": {"accept": false, "reason": "..."}}
`assemble` takes the accepted ones in seeded order (caps and minimums from pool-introducing.json)
and writes the tune half into the repository and the holdout half outside it. An entry with "half" keeps that
half, so a later correction never moves a case from one half to the other.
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
import build_set  # noqa: E402
from gitio import clone, git  # noqa: E402

_FOLDER = Path(__file__).resolve().parent / 'python'
_TRUTH_KEYS = ('file', 'function', 'failing_input', 'scope')


def _is_moved(repo: Path, intro: str, parent: str, contents: List[str]) -> bool:
    """Lines the pull request also deleted elsewhere were moved or re-indented, not written there"""
    deleted = {line[1:].strip() for line in git(repo, 'diff', '-U0', parent, intro).splitlines()
               if line.startswith('-') and not line.startswith('---')}
    telling = [c for c in contents if len(c) > 8]
    return not telling or sum(c in deleted for c in telling) > len(telling) / 2


def introducing_change(repo: Path, fix: dict, limits: dict) -> Optional[dict]:
    """The merged pull request that wrote at least 60% of the lines the fix removed"""
    blamed: Dict[str, List[str]] = {}
    for path, numbers in build_set._removed_lines(repo, fix).items():
        ranges = [arg for n in numbers for arg in ('-L', '{},{}'.format(n, n))]
        owner = ''
        for row in git(repo, 'blame', '--first-parent', '--line-porcelain', *ranges, fix['parent'], '--',
                       path).splitlines():
            if re.match(r'^[0-9a-f]{40} \d+ \d+', row):
                owner = row[:40]
            elif row.startswith('\t'):
                blamed.setdefault(owner, []).append(row[1:].strip())
    if not blamed:
        return None
    sha, contents = max(sorted(blamed.items()), key=lambda item: len(item[1]))
    if len(contents) < 0.6 * sum(map(len, blamed.values())):
        return None
    parents, subject = git(repo, 'log', '-1', '--format=%P%x00%s', sha).strip().split('\x00', 1)
    number = next((m.group(1) for m in (p.search(subject) for p in build_set._PR_SUBJECT) if m), None)
    if not parents or not number:
        return None
    parent = parents.split()[0]
    source = [r for r in build_set._numstat(repo, parent, sha) if build_set.is_source(r[2])]
    if not source or len(source) > limits['max_files'] or sum(a + d for a, d, _ in source) > limits['max_lines'] \
            or _is_moved(repo, sha, parent, contents):
        return None
    return {'mode': 'introducing', 'base': parent, 'head': sha, 'introduced_by': int(number)}


def candidates(config: dict, clones: Path, used: set) -> List[dict]:
    """All candidates, repositories taken in turn so that reading them in order stays mixed"""
    rng = random.Random(config['seed'])
    per_repo: Dict[str, List[dict]] = {}
    for entry in rng.sample(config['pool'], len(config['pool'])):
        repo = clone(entry['owner'], entry['repo'], clones)
        key = '{}/{}'.format(entry['owner'], entry['repo'])
        fixes = build_set.pull_requests(repo, entry['tip'], config['since'])
        for fix in rng.sample(fixes, len(fixes)):
            case_id = '{}-{}'.format(entry['repo'], fix['number'])
            if len(per_repo.get(key, [])) >= config['candidates_per_repo']:
                break
            if case_id in used or build_set.classify(repo, fix, config['limits']) != 'bugfix':
                continue
            target = introducing_change(repo, fix, config['limits'])
            if target:
                per_repo.setdefault(key, []).append(
                    {'id': case_id, 'owner': entry['owner'], 'repo': entry['repo'], 'number': fix['number'],
                     'kind': 'bugfix', 'date': fix['date'], 'commit': fix['commit'], 'group': 'introducing',
                     'tags': build_set.tags_of(repo, fix), **target})
        print('{}: {} candidate(s)'.format(key, len(per_repo.get(key, []))))
    ordered: List[dict] = []
    while any(per_repo.values()):
        ordered += [rows.pop(0) for rows in per_repo.values() if rows]
    return ordered


def pick(ordered: List[dict], review: dict, config: dict) -> List[dict]:
    """Accepted candidates in order: first what the minimums need, then the rest, within the repository cap"""
    accepted = [{**c, 'scope': review[c['id']]['scope']} for c in ordered if review.get(c['id'], {}).get('accept')]
    # cases that already have a half stay in the set
    chosen: List[dict] = [c for c in accepted if review[c['id']].get('half')]

    def take(want: int, is_wanted) -> None:
        for case in accepted:
            if len(chosen) >= config['total'] or sum(map(is_wanted, chosen)) >= want:
                return
            same_repo = sum(c['repo'] == case['repo'] for c in chosen)
            if case not in chosen and is_wanted(case) and same_repo < config['per_repo_max']:
                chosen.append(case)

    for scope, minimum in config['minimum'].items():
        take(minimum, lambda case, scope=scope: case['scope'] == scope)
    take(config['total'], lambda case: True)
    short = [s for s, n in config['minimum'].items() if sum(c['scope'] == s for c in chosen) < n]
    if len(chosen) < config['total'] or short:
        # a smaller set is better than a doubtful case
        print('note: {}/{} cases, short of: {}'.format(len(chosen), config['total'], ', '.join(short) or 'none'))
    return chosen


def _split(cases: List[dict], seed: int, pinned: Dict[str, str]) -> None:
    rng = random.Random(seed)
    sizes = {'tune': 0, 'holdout': 0}
    for case in cases:
        if case['id'] in pinned:
            case['half'] = pinned[case['id']]
            sizes[case['half']] += 1
    for scope in sorted({c['scope'] for c in cases}):
        group = [c for c in cases if c['scope'] == scope and c['id'] not in pinned]
        for case in rng.sample(group, len(group)):
            case['half'] = min(sizes, key=sizes.get)  # the smaller half, tune on a tie
            sizes[case['half']] += 1


def assemble(config: dict, ordered: List[dict], review: dict, holdout: Path) -> str:
    cases = pick(ordered, review, config)
    _split(cases, config['seed'], {c['id']: review[c['id']]['half'] for c in cases if review[c['id']].get('half')})
    outputs = {'tune': (_FOLDER / 'introducing.json', _FOLDER / 'truth-tune-introducing.json'),
               'holdout': (holdout, holdout.with_name('truth-' + holdout.name))}
    digest = ''
    for half, (set_file, truth_file) in outputs.items():
        mine = sorted((c for c in cases if c['half'] == half), key=lambda c: c['id'])
        truth = {c['id']: {k: review[c['id']][k] for k in _TRUTH_KEYS} for c in mine}
        shown = [{k: v for k, v in c.items() if k != 'scope'} for c in mine]
        text = json.dumps({'seed': config['seed'], 'cases': shown}, indent=1) + '\n'
        set_file.write_text(text, encoding='utf-8')
        truth_file.write_text(json.dumps(truth, indent=1) + '\n', encoding='utf-8')
        if half == 'holdout':
            digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
    (_FOLDER / 'holdout-introducing.sha256').write_text(digest + '\n', encoding='utf-8')
    return digest


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='command', required=True)
    first = commands.add_parser('candidates')
    first.add_argument('--clones', type=Path, required=True)
    first.add_argument('--out', type=Path, required=True)
    first.add_argument('--used', type=Path, nargs='*', default=[], help='sets whose cases are not taken again')
    second = commands.add_parser('assemble')
    second.add_argument('--candidates', type=Path, required=True)
    second.add_argument('--review', type=Path, required=True)
    second.add_argument('--holdout', type=Path, required=True)
    args = parser.parse_args()
    config = json.loads((_FOLDER / 'pool-introducing.json').read_text(encoding='utf-8'))
    if args.command == 'candidates':
        used = {c['id'] for path in args.used for c in json.loads(path.read_text(encoding='utf-8'))['cases']}
        ordered = candidates(config, args.clones, used)
        args.out.write_text(json.dumps(ordered, indent=1) + '\n', encoding='utf-8')
        print('{} candidate(s)'.format(len(ordered)))
    else:
        if _FOLDER.parent.parent in args.holdout.resolve().parents:
            parser.error('--holdout must be outside the repository')
        read = lambda path: json.loads(path.read_text(encoding='utf-8'))  # noqa: E731
        print('holdout sha256:', assemble(config, read(args.candidates), read(args.review), args.holdout))
    return 0


if __name__ == '__main__':
    sys.exit(main())
