"""Incremental cache keyed by content hash: only changed files are parsed again"""
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Tuple

# bump when the parser output shape changes (invalidates old caches)
CACHE_VERSION = 1


def _load(cache_file: Path) -> dict:
    try:
        data = json.loads(cache_file.read_text(encoding='utf-8'))
        return data['files'] if data.get('version') == CACHE_VERSION else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def parse_with_cache(cache_file: Path, paths: Iterable[Path],
                     parse: Callable[[Path, str], Any]) -> Iterator[Tuple[Path, Any]]:
    """Yield (path, parse result). Results must be JSON serializable"""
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
