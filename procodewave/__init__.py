"""Standalone developer local ProCodeWave package."""

import sys
from pathlib import Path

__version__ = "1.4.0"


def _use_bundled_wheels() -> None:
    """npx·clone 실행처럼 pip 설치를 거치지 않은 경우 동봉한 wheels 를 사용 (설치본이 있으면 그쪽 우선)."""
    wheels = Path(__file__).resolve().parent.parent / "wheels"
    sys.path.extend(str(p) for p in sorted(wheels.glob("*.whl")) if str(p) not in sys.path)


_use_bundled_wheels()

from procodewave.core.trust import harden_process_environment  # noqa: E402

harden_process_environment()
