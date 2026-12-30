"""C# projects as units, read from project files as plain XML (nothing is evaluated)."""
from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Dict, List


class ProjectMap:
    def __init__(self, references: Dict[str, List[str]], unsure: frozenset = frozenset()):
        self.depends = references      # project file > project files it references
        self.unsure = unsure           # projects whose references are not all known
        self.folders = sorted(((posixpath.dirname(p), p) for p in references), key=lambda f: -len(f[0]))

    def unit_of(self, file: str) -> str:
        """The nearest project above the file; '' when there is none or it cannot be read fully"""
        project = next((p for folder, p in self.folders if not folder or file.startswith(folder + '/')), '')
        return '' if project in self.unsure else project

    @classmethod
    def read(cls, root: Path) -> 'ProjectMap':
        references: Dict[str, List[str]] = {}
        unsure = set()
        for path in root.rglob('*.csproj'):
            project = path.relative_to(root).as_posix()
            references[project] = []
            text = path.read_bytes()
            try:
                if b'<!DOCTYPE' in text or b'<!ENTITY' in text:
                    raise ElementTree.ParseError('document type')
                tree = ElementTree.fromstring(text)
            except ElementTree.ParseError:
                unsure.add(project)
                continue
            for element in tree.iter():
                include = element.get('Include', '').replace('\\', '/')
                if element.tag.split('}')[-1] != 'ProjectReference' or not include:
                    continue
                if '$(' in include:
                    unsure.add(project)
                else:
                    references[project].append(posixpath.normpath(posixpath.join(posixpath.dirname(project), include)))
        return cls(references, frozenset(unsure))
