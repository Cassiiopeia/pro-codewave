"""Standalone developer local ProCodeWave package."""

import sys
from pathlib import Path

__version__ = "1.10.0"


def _use_bundled_wheels() -> None:
    """Use the bundled wheels when run without pip install (npx, clone); installed packages win."""
    wheels = Path(__file__).resolve().parent.parent / "wheels"
    sys.path.extend(str(p) for p in sorted(wheels.glob("*.whl")) if str(p) not in sys.path)


_use_bundled_wheels()

from procodewave.core.trust import harden_process_environment  # noqa: E402

harden_process_environment()
