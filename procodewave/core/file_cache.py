"""파일 내용 해시 기반 증분 캐시: 바뀐 파일만 다시 파싱"""
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Tuple

# 파서 출력 형태가 바뀌면 올림 (이전 캐시 무효)
CACHE_VERSION = 1


def _load(cache_file: Path) -> dict:
    try:
        data = json.loads(cache_file.read_text(encoding='utf-8'))
        return data['files'] if data.get('version') == CACHE_VERSION else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def parse_with_cache(cache_file: Path, paths: Iterable[Path],
                     parse: Callable[[Path, str], Any]) -> Iterator[Tuple[Path, Any]]:
    """(경로, 파싱 결과) 순회. 결과는 JSON 으로 저장 가능한 값"""
    previous, current = _load(cache_file), {}
    for path in paths:
        try:
            content = path.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            continue
        digest = hashlib.sha1(content.encode('utf-8', 'replace')).hexdigest()
        entry = previous.get(str(path))
        if not entry or entry['hash'] != digest:
            entry = {'hash': digest, 'result': parse(path, content)}
        current[str(path)] = entry
        yield path, entry['result']
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps({'version': CACHE_VERSION, 'files': current}, ensure_ascii=False), encoding='utf-8')
