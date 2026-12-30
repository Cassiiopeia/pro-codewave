"""Exported components from the source AndroidManifest.xml files (before the build merges them)"""
from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from typing import List

_ANDROID = '{http://schemas.android.com/apk/res/android}'
_COMPONENT_TAGS = {'activity': 'activity', 'activity-alias': 'activity', 'service': 'service',
                   'receiver': 'receiver', 'provider': 'provider'}
MANIFEST_NAME = 'AndroidManifest.xml'


@dataclass
class Component:
    kind: str          # activity | service | receiver | provider
    name: str          # as written: ".MainActivity" or a full name
    file: str
    line: int
    has_permission: bool
    actions: List[str] = field(default_factory=list)

    @property
    def simple_name(self) -> str:
        return self.name.split('.')[-1]


def exported_components(path: str, text: str) -> List[Component]:
    """Components another app can start. A manifest that cannot be parsed or declares entities gives none"""
    # untrusted XML: no DTD, so no entity expansion
    if '<!DOCTYPE' in text or '<!ENTITY' in text:
        return []
    try:
        root = ElementTree.fromstring(text.encode('utf-8'))
    except ElementTree.ParseError:
        return []
    application = root.find('application')
    if application is None:
        return []
    found: List[Component] = []
    for element in application:
        kind = _COMPONENT_TAGS.get(element.tag)
        if kind is None or element.get(_ANDROID + 'exported') != 'true':
            continue
        name = element.get(_ANDROID + 'targetActivity') or element.get(_ANDROID + 'name', '')
        permissions = ('permission', 'readPermission', 'writePermission')
        has_permission = any(source.get(_ANDROID + key) for source in (element, application) for key in permissions)
        line = next((number for number, row in enumerate(text.split('\n'), 1)
                     if element.get(_ANDROID + 'name', '') in row), 1)
        actions = [a.get(_ANDROID + 'name', '') for a in element.iter('action')]
        found.append(Component(kind, name, path, line, has_permission, actions))
    return found
