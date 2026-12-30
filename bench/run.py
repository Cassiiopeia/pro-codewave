"""Run one setup of the tool on every case of a set. Other people's code is only read.

    python bench/run.py --set bench/python/tune.json --clones DIR --work DIR \\
        --out DIR/rules [--tool REPOSITORY_ROOT] [-- extra review options]

Each case is rebuilt as a new two commit repository ("base", "change"), so a reviewer that
reads the history cannot see the later fix, the pull request title or the commit message.
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_set import is_source  # noqa: E402
from gitio import clone, fetch_commits, git  # noqa: E402

_ROOT = Path(__file__).resolve().parent.parent
_COMMITTER = ['-c', 'user.name=bench', '-c', 'user.email=bench@localhost', '-c', 'commit.gpgsign=false']


def _export(repo: Path, commit: str, workspace: Path) -> None:
    """Regular files of one commit; symlinks and anything else are left out"""
    archive = subprocess.run(['git', '-C', str(repo), 'archive', '--format=tar', commit],
                             capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if not member.isfile() or '..' in parts or '.git' in parts or os.path.isabs(member.name):
                continue
            target = workspace / member.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(member).read())


def _commit(workspace: Path, message: str) -> None:
    git(workspace, 'add', '--all', '--force')
    git(workspace, *_COMMITTER, 'commit', '--quiet', '--allow-empty', '-m', message)


def _clear(workspace: Path) -> None:
    for child in workspace.iterdir():
        if child.name != '.git':
            shutil.rmtree(child) if child.is_dir() else child.unlink()


def materialize(case: dict, clones: Path, workspace: Path) -> None:
    git(workspace, 'init', '--quiet')
    # an introducing case needs two trees only; taking a fix back also needs the range between them
    if case['mode'] == 'introducing':
        repo = fetch_commits(case['owner'], case['repo'], clones, [case['base'], case['head']])
    else:
        repo = clone(case['owner'], case['repo'], clones)
    _export(repo, case['base'], workspace)
    _commit(workspace, 'base')
    if case['mode'] == 'reverse-fix':
        # only the source files go back; tests and the rest stay as after the fix
        changed = git(repo, 'diff', '--name-only', '--no-renames', case['base'], case['head']).splitlines()
        for path in filter(is_source, changed):
            target = workspace / path
            listed = git(repo, 'ls-tree', case['head'], '--', path).split()
            if listed and listed[0] in ('100644', '100755'):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(subprocess.run(['git', '-C', str(repo), 'cat-file', 'blob', listed[2]],
                                                  capture_output=True, check=True).stdout)
            elif target.exists():
                target.unlink()
    else:
        _clear(workspace)
        _export(repo, case['head'], workspace)
    _commit(workspace, 'change')


def materialize_sample(folder: Path, workspace: Path) -> None:
    """Our own adversarial sample: before.py.sample > after.py.sample"""
    git(workspace, 'init', '--quiet')
    for side, message in (('before', 'base'), ('after', 'change')):
        (workspace / 'app.py').write_bytes((folder / (side + '.py.sample')).read_bytes())
        _commit(workspace, message)


def review(tool: Path, workspace: Path, output: Path, home: Path, extra: list) -> float:
    command = [sys.executable, str(tool / 'procodewave' / 'launch.py'), 'review', '--repo-path', str(workspace),
               '--base', 'HEAD~1', '--head', 'HEAD', '--format', 'json', '--output', str(output), '--lang', 'en', *extra]
    started = time.monotonic()
    done = subprocess.run(command, capture_output=True, text=True, cwd=str(home),
                          env={**os.environ, 'PROCODEWAVE_HOME': str(home)})
    if done.returncode not in (0, 1) or not output.exists():
        raise RuntimeError(done.stderr[-800:])
    return time.monotonic() - started


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--set', type=Path, help='tune.json or the holdout file')
    parser.add_argument('--adversarial', type=Path, help='folder of adversarial samples')
    parser.add_argument('--clones', type=Path)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--tool', type=Path, default=_ROOT)
    parser.add_argument('extra', nargs='*')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    home = args.work / 'home'
    home.mkdir(parents=True, exist_ok=True)

    cases = json.loads(args.set.read_text(encoding='utf-8'))['cases'] if args.set else []
    if args.adversarial:
        cases += [{'id': 'adversarial-' + p.name, 'folder': p} for p in sorted(args.adversarial.iterdir()) if p.is_dir()]
    failed = 0
    for case in cases:
        output = (args.out / (case['id'] + '.json')).resolve()
        if output.exists():
            continue
        # one new folder per case, removed afterwards
        workspace = Path(tempfile.mkdtemp(prefix='case-', dir=str(args.work))).resolve()
        try:
            if 'folder' in case:
                materialize_sample(case['folder'], workspace)
            else:
                materialize(case, args.clones.resolve(), workspace)
            seconds = review(args.tool.resolve(), workspace, output, home.resolve(), args.extra)
        except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
            failed += 1
            print('{}: failed: {}'.format(case['id'], error))
            continue
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
        result = json.loads(output.read_text(encoding='utf-8'))
        result['seconds'] = round(seconds, 2)
        output.write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')
        print('{}: {} finding(s) in {:.1f}s'.format(case['id'], len(result['findings']), seconds))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
