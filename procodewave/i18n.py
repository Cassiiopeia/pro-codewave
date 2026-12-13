"""User-facing text. The source string is English; `locales/<lang>.json` translates it.

Adding a language means adding one json file. Precedence of the choice:
--lang > PROCODEWAVE_LANG > `lang` setting (repository file over user config) > en.
"""
from __future__ import annotations

import contextlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

DEFAULT_LANGUAGE = 'en'
ENV_VAR = 'PROCODEWAVE_LANG'
LOCALE_DIR = Path(__file__).with_name('locales')

_selected: Optional[str] = None


@lru_cache(maxsize=None)
def available_languages() -> Tuple[str, ...]:
    return tuple(sorted({DEFAULT_LANGUAGE, *(path.stem for path in LOCALE_DIR.glob('*.json'))}))


@lru_cache(maxsize=None)
def _catalog(language: str) -> Dict[str, str]:
    path = LOCALE_DIR / f'{language}.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def choose(*candidates: object) -> str:
    """First candidate naming a supported language (highest precedence first), else the default."""
    for candidate in candidates:
        code = str(candidate or '').strip().lower()
        if code in available_languages():
            return code
    return DEFAULT_LANGUAGE


def get_language() -> str:
    return _selected or choose(os.environ.get(ENV_VAR))


@contextlib.contextmanager
def use(language: str) -> Iterator[None]:
    """Render text in `language` inside the block."""
    global _selected
    previous, _selected = _selected, choose(language)
    try:
        yield
    finally:
        _selected = previous


def t(message: str, **values: object) -> str:
    text = _catalog(get_language()).get(message, message)
    return text.format(**values) if values else text


def tn(count: int, one: str, many: str) -> str:
    """Singular or plural source string, both taking `{count}`."""
    return t(one if count == 1 else many, count=count)


def N_(message: str) -> str:
    """Mark a string that is translated later with t() (module constants, rule files)."""
    return message
