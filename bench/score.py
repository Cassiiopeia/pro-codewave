"""Blind judging packets and the score table. See bench/README.md for the file shapes.

    python bench/score.py packet --runs rules=DIR ai-diff=DIR --out packet.json --key key.json
    python bench/score.py table --set FILE --truth FILE --key key.json --judgements A.json B.json
"""
import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_set import is_test_path  # noqa: E402

VERDICTS = ('correct', 'false', 'unsure')


def _read(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def packet(runs: Dict[str, Path], seed: int = 125):
    """Findings of all setups, merged and shuffled, so a checker cannot tell which setup wrote one"""
    findings: Dict[str, dict] = {}
    key: Dict[str, dict] = {'setups': {}, 'findings': {}, 'test_findings': {}}
    for setup, folder in runs.items():
        files = sorted(folder.glob('*.json'))
        key['setups'][setup] = [f.stem for f in files]
        for file in files:
            for found in _read(file)['findings']:
                # test files are noise by the owner's rule: counted, not judged
                if is_test_path(found.get('file', '')):
                    key['test_findings'][setup] = key['test_findings'].get(setup, 0) + 1
                    continue
                shown = {'case': file.stem, 'file': found.get('file', ''), 'line': found.get('line', 0),
                         'message': found.get('message', '')}
                ident = hashlib.sha1(json.dumps(shown, sort_keys=True).encode('utf-8')).hexdigest()[:10]
                findings[ident] = shown
                key['findings'].setdefault(ident, []).append(setup)
    order = random.Random(seed).sample(sorted(findings), len(findings))
    return [{'id': i, **findings[i]} for i in order], key


def table(cases: List[dict], truth: Dict[str, dict], key: dict, checkers: List[Dict[str, dict]]) -> str:
    """Counts only what both checkers agree on; every disagreement is listed"""
    missing = [i for i in key['findings'] if any(i not in c for c in checkers)]
    if missing:
        raise ValueError('{} finding(s) are not judged by every checker: {}'.format(len(missing), missing[:5]))
    agreed, targets, disputed = {}, set(), []
    for ident in key['findings']:
        first, second = (c[ident] for c in checkers)
        if first['verdict'] not in VERDICTS or second['verdict'] not in VERDICTS:
            raise ValueError('verdict must be one of {}: {}'.format(VERDICTS, ident))
        if (first['verdict'], bool(first.get('is_target'))) != (second['verdict'], bool(second.get('is_target'))):
            disputed.append(ident)
        else:
            agreed[ident] = first['verdict']
            if first.get('is_target'):
                targets.add(ident)

    case_of = key.get('cases', {})
    # a case whose truth did not hold up on a second reading stays in its set but is not counted
    excluded = sorted(c['id'] for c in cases if truth.get(c['id'], {}).get('excluded'))
    bugs = {c['id']: c for c in cases if c['kind'] == 'bugfix' and c['id'] not in excluded}
    found_by: Dict[str, set] = {case: set() for case in bugs}
    lines = ['| setup | bug cases | found | missed | findings | correct | false | unsure | disputed | in test files |',
             '|---|---|---|---|---|---|---|---|---|---|']
    for setup, ran in key['setups'].items():
        mine = [i for i, setups in key['findings'].items() if setup in setups]
        counts = Counter(agreed.get(i, 'disputed') for i in mine)
        for ident in mine:
            case = case_of.get(ident)
            if ident in targets and case in found_by:
                found_by[case].add(setup)
        ran_bugs = [c for c in ran if c in bugs]
        hit = sum(setup in found_by[c] for c in ran_bugs)
        lines.append('| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |'.format(
            setup, len(ran_bugs), hit, len(ran_bugs) - hit, len(mine),
            counts['correct'], counts['false'], counts['unsure'], counts['disputed'],
            key.get('test_findings', {}).get(setup, 0)))

    lines += ['', 'Found by (bug cases):', '', '| setups that found it | cases |', '|---|---|']
    overlap = Counter(' + '.join(sorted(s)) or 'none' for s in found_by.values())
    lines += ['| {} | {} |'.format(name, count) for name, count in sorted(overlap.items())]
    if 'ai-diff' in key['setups']:
        for setup in key['setups']:
            if setup != 'ai-diff':
                only = sorted(c for c, s in found_by.items() if setup in s and 'ai-diff' not in s)
                lines.append('\n`{}` found, `ai-diff` missed: {} {}'.format(setup, len(only), ', '.join(only)))
    # mode first: a fix taken back (reverse-fix) is much easier than the change that brought the bug in
    tags = {'mode': lambda c: bugs[c].get('mode'), 'scope': lambda c: truth.get(c, {}).get('scope'),
            'group': lambda c: bugs[c].get('group', 'main')}
    for tag, kind_of in tags.items():
        rows: Dict[str, list] = {}
        for case in bugs:
            rows.setdefault(kind_of(case) or '?', []).append(case)
        lines += ['', '| bug {} | cases | {} |'.format(tag, ' | '.join(key['setups'])),
                  '|---|---|' + '---|' * len(key['setups'])]
        for kind, row in sorted(rows.items()):
            lines.append('| {} | {} | {} |'.format(
                kind, len(row), ' | '.join(str(sum(s in found_by[c] for c in row)) for s in key['setups'])))
    controls = {c['id'] for c in cases if c['kind'] == 'control'}
    if controls:
        # correct code: every finding called false here is noise, a `correct` one needs a second look
        lines += ['', '| setup | control cases | with a finding | false | correct | unsure or disputed |',
                  '|---|---|---|---|---|---|']
        for setup, ran in key['setups'].items():
            mine = [i for i, setups in key['findings'].items() if setup in setups and case_of.get(i) in controls]
            counts = Counter(agreed.get(i, 'disputed') for i in mine)
            lines.append('| {} | {} | {} | {} | {} | {} |'.format(
                setup, len(controls.intersection(ran)), len({case_of[i] for i in mine}), counts['false'],
                counts['correct'], counts['unsure'] + counts['disputed']))
    lines += ['', 'Excluded bug cases (truth not upheld): ' + (', '.join(excluded) or 'none')]
    lines += ['', 'Disputed findings: ' + (', '.join(sorted(disputed)) or 'none')]
    return '\n'.join(lines) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('packet')
    make.add_argument('--runs', nargs='+', required=True, help='setup=folder')
    make.add_argument('--out', type=Path, required=True)
    make.add_argument('--key', type=Path, required=True)
    show = commands.add_parser('table')
    show.add_argument('--set', type=Path, nargs='+', required=True, help='one or more sets scored together')
    show.add_argument('--truth', type=Path, nargs='+', required=True)
    show.add_argument('--key', type=Path, required=True)
    show.add_argument('--judgements', type=Path, nargs=2, required=True)
    args = parser.parse_args()
    if args.command == 'packet':
        shown, key = packet({name: Path(folder) for name, folder in (r.split('=', 1) for r in args.runs)})
        key['cases'] = {item['id']: item['case'] for item in shown}
        args.out.write_text(json.dumps(shown, indent=1) + '\n', encoding='utf-8')
        args.key.write_text(json.dumps(key, indent=1) + '\n', encoding='utf-8')
        print('{} finding(s) to judge'.format(len(shown)))
    else:
        checkers = [{row['id']: row for row in _read(path)} for path in args.judgements]
        cases = [case for path in args.set for case in _read(path)['cases']]
        truth = {ident: row for path in args.truth for ident, row in _read(path).items()}
        print(table(cases, truth, _read(args.key), checkers), end='')
    return 0


if __name__ == '__main__':
    sys.exit(main())
