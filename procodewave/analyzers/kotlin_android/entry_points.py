"""Android entry points of a call graph: code the framework or dependency injection calls, not the repository"""
from __future__ import annotations

from typing import List, Optional

from procodewave.core.callgraph import CallGraph, EntryPoint, Function

from .project import Project
from .source import Block, Source

# methods the framework calls, per component kind
CALLBACKS = {
    'activity': {'onCreate', 'onStart', 'onResume', 'onPause', 'onStop', 'onDestroy', 'onRestart', 'onNewIntent',
                 'onActivityResult', 'onRequestPermissionsResult', 'onOptionsItemSelected', 'onCreateOptionsMenu',
                 'onSaveInstanceState', 'onRestoreInstanceState', 'onBackPressed', 'onConfigurationChanged'},
    'fragment': {'onAttach', 'onCreate', 'onCreateView', 'onViewCreated', 'onStart', 'onResume', 'onPause',
                 'onStop', 'onDestroyView', 'onDestroy', 'onDetach', 'onActivityResult', 'onOptionsItemSelected',
                 'onCreateDialog', 'onSaveInstanceState'},
    'service': {'onCreate', 'onStartCommand', 'onBind', 'onUnbind', 'onDestroy', 'onMessageReceived',
                'onNewToken', 'onStartJob', 'onStopJob', 'onHandleIntent'},
    'receiver': {'onReceive', 'onUpdate', 'onEnabled', 'onDisabled', 'onDeleted'},
    'provider': {'onCreate', 'query', 'insert', 'update', 'delete', 'getType', 'openFile', 'call'},
    'worker': {'doWork'},
}
_HILT_PROVIDERS = {'Provides', 'Binds'}


def _block_of(source: Source, function: Function) -> Optional[Block]:
    """The `fun` block the engine's line range points at (its line may be an annotation above)"""
    for block in source.blocks:
        if block.kind == 'fun' and block.name == function.name \
                and function.line <= source.line_of(block.start) and source.line_of(block.start) <= function.end_line:
            return block
    return None


def _classify(project: Project, source: Source, block: Block) -> str:
    if 'Composable' in block.annotations:
        return 'composable'
    if _HILT_PROVIDERS & set(block.annotations):
        return 'hilt'
    owner = next((b for b in reversed(source.around(block.start)) if b.kind in ('class', 'object')), None)
    kind = project.kind_of(owner) if owner else ''
    if kind == 'viewmodel':
        is_hidden = any(word in block.header.split() for word in ('private', 'protected', 'internal'))
        return '' if is_hidden else 'viewmodel'
    return kind if block.name in CALLBACKS.get(kind, set()) else ''


def find_entry_points(graph: CallGraph, project: Project) -> List[EntryPoint]:
    exported = {}
    for component in project.components:
        found = project.find_class(component)
        if found:
            exported[(found[0].path, found[1].start)] = component
    entries: List[EntryPoint] = []
    for function in graph.functions.values():
        source = project.sources.get(function.file)
        block = _block_of(source, function) if source else None
        kind = _classify(project, source, block) if block else ''
        if not kind:
            continue
        owner = next((b for b in reversed(source.around(block.start)) if b.kind in ('class', 'object')), None)
        label = '{}.{}'.format(owner.name, function.name) if owner else function.name
        component = exported.get((source.path, owner.start)) if owner else None
        if component:
            label += ' (exported {})'.format(component.kind)
        entries.append(EntryPoint(function.id, kind, label))
    return entries
