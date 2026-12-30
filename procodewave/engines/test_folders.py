"""The Java, Kotlin, JavaScript and C/C++ frontends of Joern drop test folders: they are staged under another name"""
import re

LANGUAGES_LOSING_TESTS = ('c', 'java', 'javascript', 'kotlin')
_DROPPED_FOLDER = re.compile(r'^(?:tests?|__tests__)$', re.IGNORECASE)
# the staged name must not contain "test" at all (Kotlin and JavaScript match part of a name): it is written in hex
_STAGED_FOLDER = re.compile(r'pcwkept([0-9a-f]+)x')


def staged_path(relative: str) -> str:
    """Repository path > the path the parser gets"""
    *folders, name = relative.split('/')
    return '/'.join([f'pcwkept{f.encode().hex()}x' if _DROPPED_FOLDER.match(f) else f for f in folders] + [name])


def original_paths(export_text: str) -> str:
    return _STAGED_FOLDER.sub(lambda found: bytes.fromhex(found[1]).decode(), export_text)
