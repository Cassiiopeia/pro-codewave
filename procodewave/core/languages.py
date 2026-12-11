"""언어 정의 조회 (원본: languages.json)"""
import json
from pathlib import Path
from typing import Dict, List

_DATA = json.loads(Path(__file__).with_name('languages.json').read_text(encoding='utf-8'))
PROFILES: Dict[str, dict] = _DATA['profiles']
FENCE_LANGUAGES: Dict[str, str] = _DATA['fences']
DEFAULT_ANALYZERS: Dict[str, List[str]] = {name: spec['analyzers'] for name, spec in PROFILES.items()}
EXTENSION_PROFILES: Dict[str, str] = {ext: name for name, spec in PROFILES.items() for ext in spec['extensions']}
JAVA_MARKERS = PROFILES['java-web']['markers']


def profile_by_marker(base_dir: Path) -> str:
    """빌드 파일로 프로파일 추정, 없으면 generic"""
    for name, spec in PROFILES.items():
        if any(any(base_dir.glob(marker)) for marker in spec['markers']):
            return name
    return 'generic'
