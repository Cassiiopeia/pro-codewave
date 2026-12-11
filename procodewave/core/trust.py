"""검토 대상 저장소의 설정을 믿을 수 있는지 판단"""
import json
import os
from pathlib import Path


def is_fork_pull_request() -> bool:
    """GitHub Actions 의 fork PR (설정 파일을 외부인이 바꿀 수 있음)"""
    event = os.environ.get('GITHUB_EVENT_PATH')
    if not event:
        return False
    try:
        pull = json.loads(Path(event).read_text(encoding='utf-8'))['pull_request']
        return pull['head']['repo']['full_name'] != pull['base']['repo']['full_name']
    except (OSError, ValueError, KeyError, TypeError):
        return False
