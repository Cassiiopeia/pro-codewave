"""고정한 공개 저장소의 전체 코드를 검사해 규칙별 지적 수를 기준값과 비교

사용: python scripts/corpus_check.py [--update] [--work <폴더>]
"""
import argparse
import collections
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from procodewave import tools  # noqa: E402
from procodewave.core.pipeline import run_review  # noqa: E402

BASELINE = ROOT / 'tests' / 'corpus.json'
FETCH_ATTEMPTS = 3
FETCH_TIMEOUT_SECONDS = 180
# git 의 빈 트리: 기준으로 쓰면 모든 줄이 추가된 줄
EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
# 이 도구가 없으면 건수가 달라지므로 비교하지 않음 (gosec 은 Go 가 있는 환경만)
REQUIRED_TOOLS = ('semgrep', 'ruff', 'bandit', 'eslint', 'gosec')


def checkout(folder: Path, url: str, commit: str) -> Path:
    # 이미 받은 커밋은 다시 받지 않음, 받다 만 폴더는 지우고 새로
    if _switch_to(folder, commit):
        return folder
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', str(folder)], check=True)
        try:
            subprocess.run(['git', '-C', str(folder), 'fetch', '-q', '--depth', '1', url, commit], check=True,
                           timeout=FETCH_TIMEOUT_SECONDS)
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == FETCH_ATTEMPTS:
                raise
    if not _switch_to(folder, commit):
        raise RuntimeError(f'checkout 실패: {url} {commit}')
    return folder


def _switch_to(folder: Path, commit: str) -> bool:
    if not (folder / '.git').is_dir():
        return False
    done = subprocess.run(['git', '-C', str(folder), 'checkout', '-q', '--force', '--detach', commit],
                          capture_output=True)
    return done.returncode == 0


def count_findings(repo: Path) -> dict:
    result = run_review(repo, EMPTY_TREE, 'HEAD')
    for note in result.notes:
        print(f'  안내: {note}')
    counts = collections.Counter(finding.rule_id for finding in result.findings)
    return dict(sorted(counts.items()))


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser()
    parser.add_argument('--update', action='store_true', help='측정값을 기준값으로 기록')
    parser.add_argument('--work', default=str(Path(tempfile.gettempdir()) / 'procodewave-corpus'))
    args = parser.parse_args()
    for name in REQUIRED_TOOLS:
        _, reason = tools.ensure_tool(name, True)
        if reason:
            print(reason)
            return 1
    corpus = json.loads(BASELINE.read_text(encoding='utf-8'))
    is_changed = False
    for name, spec in corpus.items():
        repo = checkout(Path(args.work) / name, spec['url'], spec['commit'])
        started = time.monotonic()
        counts = count_findings(repo)
        print(f'{name}: {sum(counts.values())}건 {counts} ({time.monotonic() - started:.0f}초)')
        if counts != spec['findings']:
            is_changed = True
            print(f'  기준값: {spec["findings"]}')
        spec['findings'] = counts
    if args.update:
        BASELINE.write_text(json.dumps(corpus, indent=2) + '\n', encoding='utf-8')
        return 0
    if is_changed:
        print('지적 수가 달라짐. 의도한 변화면 --update 로 기준값을 갱신')
    return 1 if is_changed else 0


if __name__ == '__main__':
    sys.exit(main())
