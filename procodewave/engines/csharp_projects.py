"""C# projects as units, read from project files as plain XML (nothing is evaluated)."""
from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Dict, List, Optional


class ProjectMap:
    def __init__(self, references: Dict[str, List[str]]):
        self.depends = references      # project file > project files it references; empty when not all are known
        self.folders = sorted(((posixpath.dirname(p), p) for p in references), key=lambda f: -len(f[0]))

    def unit_of(self, file: str) -> str:
        """The nearest project above the file, '' when there is none"""
        return next((p for folder, p in self.folders if not folder or file.startswith(folder + '/')), '')

    @classmethod
    def read(cls, root: Path) -> 'ProjectMap':
        """One unknown reference anywhere > no units at all: a missing link would drop real targets"""
        references: Dict[str, List[str]] = {}
        for path in root.rglob('*.csproj'):
            project = path.relative_to(root).as_posix()
            included = _project_references(path)
            if included is None:
                return cls({})
            references[project] = [posixpath.normpath(posixpath.join(posixpath.dirname(project), i)) for i in included]
        # shared build files can add references to any project
        shared = [p for suffix in ('*.props', '*.targets') for p in root.rglob(suffix)]
        is_complete = (all(_project_references(p) == [] for p in shared)
                       and all(target in references for targets in references.values() for target in targets))
        return cls(references if is_complete else {})


def _project_references(path: Path) -> Optional[List[str]]:
    """ProjectReference paths as written; None when the file needs evaluating or cannot be read"""
    text = path.read_bytes()
    if b'<!DOCTYPE' in text or b'<!ENTITY' in text:
        return None
    try:
        tree = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return None
    found: List[str] = []
    for element in tree.iter():
        include = element.get('Include', '').replace('\\', '/')
        if element.tag.split('}')[-1] == 'ProjectReference' and include:
            if any(mark in include for mark in ('$(', '@(', '%(', '*', ';')):
                return None
            found.append(include)
    return found
