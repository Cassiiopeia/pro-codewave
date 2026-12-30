"""The Android project as a whole: parsed Kotlin files, manifests and what each class is"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple

from .manifest import Component, exported_components
from .source import Block, Source

# framework base class > component kind (matched against the last part of any ancestor name)
_BASE_KINDS = (('ViewModel', 'viewmodel'), ('Activity', 'activity'), ('DialogFragment', 'fragment'),
               ('Fragment', 'fragment'), ('BroadcastReceiver', 'receiver'), ('Receiver', 'receiver'),
               ('WidgetProvider', 'receiver'), ('ContentProvider', 'provider'), ('Service', 'service'),
               ('Worker', 'worker'))
_BODYLESS_CLASS = re.compile(r'\bclass\s+(\w+)(?:\s*<[^<>]*>)?(?:\s*\([^()]*\))?\s*:\s*([\w.]+)(?:\s*\([^()]*\))?[ \t]*(?=\n|$)')
# supertypes that end like a component but are not one
_NOT_COMPONENTS = {'ViewModelProvider', 'ApiService', 'Worker.Factory'}


class Project:
    def __init__(self, files: Dict[str, str], manifests: Dict[str, str]) -> None:
        self.sources = {path: Source(path, text) for path, text in files.items()}
        self.components: List[Component] = [c for path, text in manifests.items()
                                            for c in exported_components(path, text)]
        self._supertypes: Dict[str, List[str]] = {}
        for source in self.sources.values():
            for block in source.blocks:
                if block.kind == 'class' and block.name:
                    self._supertypes.setdefault(block.name, []).extend(block.supertypes)
            # a class without a body opens no block
            for name, parent in _BODYLESS_CLASS.findall(source.code):
                self._supertypes.setdefault(name, []).append(parent.split('.')[-1])

    def kind_of(self, block: Block) -> str:
        """Component kind of a class, following its parents inside the repository; '' for an ordinary class"""
        queue, seen = list(block.supertypes), set()  # type: List[str], Set[str]
        while queue:
            name = queue.pop(0)
            if name in seen:
                continue
            seen.add(name)
            if name in self._supertypes:
                queue.extend(self._supertypes[name])
                continue
            # a class from outside the repository: judged by how framework classes are named
            if name not in _NOT_COMPONENTS:
                for suffix, kind in _BASE_KINDS:
                    if name.endswith(suffix) and (kind != 'service' or name in ('Service', 'LifecycleService', 'IntentService')
                                                  or name.endswith(('FirebaseMessagingService', 'JobService', 'TileService'))):
                        return kind
        return ''

    def component_at(self, source: Source, offset: int) -> str:
        """Kind of the innermost component class (or 'composable' function) around a position"""
        for block in reversed(source.around(offset)):
            if block.kind == 'fun' and 'Composable' in block.annotations:
                return 'composable'
            if block.kind in ('class', 'object'):
                kind = self.kind_of(block)
                if kind:
                    return kind
        return ''

    def find_class(self, component: Component) -> Optional[Tuple[Source, Block]]:
        """The one class a manifest entry names; None when it cannot be told apart"""
        matches = [(source, block) for source in self.sources.values() for block in source.blocks
                   if block.kind == 'class' and block.name == component.simple_name]
        if len(matches) > 1:
            full = component.name.lstrip('.')
            matches = [m for m in matches if (m[0].package + '.' + m[1].name).endswith(full)]
        return matches[0] if len(matches) == 1 else None
