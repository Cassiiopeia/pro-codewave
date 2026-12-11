"""언어 정의 조회 (원본: procodewave/languages/<id>/language.json)"""
import json
from pathlib import Path
from typing import Dict, List

LANGUAGES_DIR = Path(__file__).resolve().parent.parent / 'languages'


def _load_profiles() -> Dict[str, dict]:
    specs = {path.parent.name: json.loads(path.read_text(encoding='utf-8'))
             for path in LANGUAGES_DIR.glob('*/language.json')}
    # order: 빌드 파일이 겹칠 때 우선순위
    return dict(sorted(specs.items(), key=lambda item: item[1]['order']))


PROFILES: Dict[str, dict] = _load_profiles()
FENCE_LANGUAGES: Dict[str, str] = {ext: name for spec in PROFILES.values() for ext, name in spec['fences'].items()}
DEFAULT_ANALYZERS: Dict[str, List[str]] = {name: spec['analyzers'] for name, spec in PROFILES.items()}
EXTENSION_PROFILES: Dict[str, str] = {ext: name for name, spec in PROFILES.items() for ext in spec['extensions']}
JAVA_MARKERS = PROFILES['java-web']['markers']


def profile_by_marker(base_dir: Path) -> str:
    """빌드 파일로 프로파일 추정, 없으면 generic"""
    for name, spec in PROFILES.items():
        if any(any(base_dir.glob(marker)) for marker in spec['markers']):
            return name
    return 'generic'
