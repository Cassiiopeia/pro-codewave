"""Which C# projects can run in one process, read from project files as plain XML (nothing is evaluated)."""
from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Dict, List, Optional, Set


class ProjectMap:
    def __init__(self, references: Dict[str, List[str]]):
        # project file > every project a process built from it contains
        self.closures = {project: self._closure(project, references) for project in references}
        self.folders = sorted(((posixpath.dirname(p), p) for p in references), key=lambda f: -len(f[0]))

    @staticmethod
    def _closure(project: str, references: Dict[str, List[str]]) -> Set[str]:
        seen, queue = {project}, [project]
        while queue:
            for referenced in references.get(queue.pop(), []):
                if referenced not in seen:
                    seen.add(referenced)
                    queue.append(referenced)
        return seen

    def project_of(self, file: str) -> Optional[str]:
        return next((project for folder, project in self.folders
                     if not folder or file.startswith(folder + '/')), None)

    def can_run_together(self, first_file: str, second_file: str) -> bool:
        """True when unsure: a file outside any project, or some project contains both"""
        first, second = self.project_of(first_file), self.project_of(second_file)
        if first is None or second is None:
            return True
        return any(first in closure and second in closure for closure in self.closures.values())

    @classmethod
    def read(cls, root: Path) -> 'ProjectMap':
        references: Dict[str, List[str]] = {}
        for path in root.rglob('*.csproj'):
            project = path.relative_to(root).as_posix()
            references[project] = []
            text = path.read_bytes()
            if b'<!DOCTYPE' in text or b'<!ENTITY' in text:
                continue
            try:
                tree = ElementTree.fromstring(text)
            except ElementTree.ParseError:
                continue
            for element in tree.iter():
                include = element.get('Include', '').replace('\\', '/')
                if element.tag.split('}')[-1] == 'ProjectReference' and include and '$(' not in include:
                    references[project].append(posixpath.normpath(posixpath.join(posixpath.dirname(project), include)))
        return cls(references)
