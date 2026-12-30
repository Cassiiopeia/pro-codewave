"""Read-only git access to other people's repositories. Nothing from them is executed."""
import os
import subprocess
from pathlib import Path

# no hooks, no fsmonitor, no external diff drivers from a cloned repository
_SAFE = ['-c', 'core.hooksPath=' + os.devnull, '-c', 'core.fsmonitor=false', '-c', 'core.quotepath=false',
         # a background gc would still be writing while the workspace is removed
         '-c', 'gc.auto=0', '-c', 'maintenance.auto=false']


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(['git', '-C', str(repo), *_SAFE, *args], capture_output=True,
                          env={**os.environ, 'GIT_LFS_SKIP_SMUDGE': '1'})
    if check and done.returncode != 0:
        raise RuntimeError('git {} failed: {}'.format(args[0], done.stderr.decode('utf-8', 'replace')[-400:]))
    return done.stdout.decode('utf-8', 'replace')


def clone(owner: str, name: str, clones: Path, since: str = '') -> Path:
    """Clone without a checkout, reused when present; with `since` only the history from that day on"""
    target = clones / '{}__{}'.format(owner, name)
    if not target.exists():
        clones.mkdir(parents=True, exist_ok=True)
        url = 'https://github.com/{}/{}.git'.format(owner, name)
        shallow = ['--shallow-since=' + since, '--single-branch'] if since else []
        git(clones, 'clone', '--quiet', '--no-checkout', *shallow, url, target.name)
    return target


def fetch_commits(owner: str, name: str, clones: Path, commits: list) -> Path:
    """Only the trees of these commits, without their history: enough to rebuild a case"""
    target = clones / '{}__{}'.format(owner, name)
    if not target.exists():
        target.mkdir(parents=True)
        git(target, 'init', '--quiet')
    missing = [c for c in commits
               if subprocess.run(['git', '-C', str(target), 'cat-file', '-e', c + '^{tree}'],
                                 capture_output=True).returncode != 0]
    if missing:
        url = 'https://github.com/{}/{}.git'.format(owner, name)
        git(target, 'fetch', '--quiet', '--no-tags', '--depth=1', url, *missing)
    return target
