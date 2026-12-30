"""Python call sites whose behaviour changed. Parsed only, never imported or run."""
from __future__ import annotations

import ast
import warnings
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

Span = Tuple[int, int]  # first and last line that make the problem
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)
# methods and indexers after which a DataFrame or an Engine is still one
_KEEPS_TYPE = {'append', 'assign', 'astype', 'copy', 'drop', 'drop_duplicates', 'dropna', 'execution_options',
               'fillna', 'join', 'loc', 'iloc', 'merge', 'rename', 'reset_index', 'set_index', 'sort_index', 'sort_values'}


class Module:
    """One parsed file: import aliases and what each local name was built from."""

    def __init__(self, source: str) -> None:
        with warnings.catch_warnings():  # the reviewed code's own escape warnings are not ours to print
            warnings.simplefilter('ignore')
            self.tree = ast.parse(source)
        self.imports: Dict[str, str] = {}
        self.scope_of: Dict[ast.AST, ast.AST] = {}
        self.values: Dict[Tuple[ast.AST, str], List[Optional[ast.expr]]] = {}
        self._index(self.tree, self.tree)

    def _index(self, node: ast.AST, scope: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            self.scope_of[child] = scope
            if isinstance(child, ast.Import):
                for alias in child.names:
                    bound = alias.asname or alias.name.split('.')[0]
                    self.imports[bound] = alias.name if alias.asname else bound
            elif isinstance(child, ast.ImportFrom) and child.module and not child.level:
                for alias in child.names:
                    self.imports[alias.asname or alias.name] = f'{child.module}.{alias.name}'
            elif isinstance(child, ast.Assign):
                for target in child.targets:
                    self._bind(scope, target, child.value)
            elif isinstance(child, ast.AnnAssign) and child.value is not None:
                self._bind(scope, child.target, child.value)
            elif isinstance(child, ast.withitem) and child.optional_vars is not None:
                self._bind(scope, child.optional_vars, child.context_expr)
            elif isinstance(child, (ast.For, ast.AsyncFor)):
                self._bind(scope, child.target, None)
            elif isinstance(child, ast.arg):
                self.values.setdefault((scope, child.arg), []).append(None)
            self._index(child, child if isinstance(child, _SCOPES) else scope)

    def _bind(self, scope: ast.AST, target: ast.AST, value: Optional[ast.expr]) -> None:
        if isinstance(target, (ast.Tuple, ast.List)):
            for item in target.elts:
                self._bind(scope, item, None)
            return
        name = self._key(target)
        if name and not self._is_update(name, value):
            # `self.x` is shared by the methods of the file
            self.values.setdefault((self.tree if '.' in name else scope, name), []).append(value)

    def _is_update(self, name: str, value: Optional[ast.expr]) -> bool:
        """`df = df.append(row)` or `df = df.loc[mask]`: the name keeps what it was built from."""
        steps = 0
        while isinstance(value, (ast.Call, ast.Attribute, ast.Subscript)):
            if self._key(value) == name:
                return steps > 0
            if isinstance(value, ast.Call):
                value = value.func
                continue
            if isinstance(value, ast.Attribute):
                if value.attr not in _KEEPS_TYPE:
                    return False
            value = value.value
            steps += 1
        return steps > 0 and value is not None and self._key(value) == name

    @staticmethod
    def _key(node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self':
            return 'self.' + node.attr
        return ''

    def value_of(self, node: ast.expr, at: ast.AST) -> Optional[ast.expr]:
        """The single expression a name holds; None when reassigned, a parameter or unknown."""
        name = self._key(node)
        if not name:
            return None
        for scope in (self.scope_of.get(at, self.tree), self.tree):
            found = self.values.get((scope, name))
            if found is not None:
                return found[0] if len(found) == 1 else None
        return None

    def dotted(self, node: ast.AST) -> str:
        """`pd.DataFrame` -> `pandas.DataFrame`; '' when the root is not an imported name."""
        if isinstance(node, ast.Attribute):
            root = self.dotted(node.value)
            return f'{root}.{node.attr}' if root else ''
        if isinstance(node, ast.Name) and (self.tree, node.id) not in self.values:
            return self.imports.get(node.id, '')
        return ''

    def built_from(self, node: ast.expr, at: ast.AST) -> str:
        value = self.value_of(node, at)
        return self.dotted(value.func) if isinstance(value, ast.Call) else ''

    def calls(self) -> Iterator[ast.Call]:
        return (node for node in ast.walk(self.tree) if isinstance(node, ast.Call))

    def literal_parts(self, node: Optional[ast.expr], at: ast.AST, depth: int = 0) -> List[str]:
        """Fixed text that is certainly inside the value: constants, joins, f-string literals."""
        if node is None or depth > 4:
            return []
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else []
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.literal_parts(node.left, at, depth + 1) + self.literal_parts(node.right, at, depth + 1)
        if isinstance(node, ast.JoinedStr):
            return [p for value in node.values for p in self.literal_parts(value, at, depth + 1)]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [p for value in node.elts for p in self.literal_parts(value, at, depth + 1)]
        return self.literal_parts(self.value_of(node, at), at, depth + 1)


def _span(node: ast.AST) -> Span:
    return node.lineno, getattr(node, 'end_lineno', None) or node.lineno


def _keywords(call: ast.Call) -> Set[str]:
    return {keyword.arg for keyword in call.keywords if keyword.arg}


def _method_calls(module: Module, *names: str) -> Iterator[ast.Call]:
    return (c for c in module.calls() if isinstance(c.func, ast.Attribute) and c.func.attr in names)


def elasticsearch_wildcard_delete(module: Module) -> Iterator[Span]:
    clients = ('elasticsearch.Elasticsearch', 'elasticsearch.AsyncElasticsearch')
    for call in _method_calls(module, 'delete'):
        indices = call.func.value  # type: ignore[attr-defined]
        if not (isinstance(indices, ast.Attribute) and indices.attr == 'indices'
                and module.built_from(indices.value, call) in clients):
            continue
        index = next((k.value for k in call.keywords if k.arg == 'index'), call.args[0] if call.args else None)
        parts = module.literal_parts(index, call)
        if any('*' in part for part in parts) or parts == ['_all']:
            yield _span(call)


def _is_pandas_object(module: Module, node: ast.expr, at: ast.AST) -> bool:
    built = module.built_from(node, at)
    return built in ('pandas.DataFrame', 'pandas.Series') or built.startswith('pandas.read_')


def pandas_append(module: Module) -> Iterator[Span]:
    for call in _method_calls(module, 'append'):
        if _is_pandas_object(module, call.func.value, call):  # type: ignore[attr-defined]
            yield _span(call)


def _has_text_column(module: Module, node: ast.expr, at: ast.AST) -> bool:
    value = module.value_of(node, at)
    if not (isinstance(value, ast.Call) and module.dotted(value.func) == 'pandas.DataFrame'
            and value.args and isinstance(value.args[0], ast.Dict)):
        return False
    return any(isinstance(column, ast.List) and column.elts
               and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in column.elts)
               for column in value.args[0].values)


def pandas_numeric_only(module: Module) -> Iterator[Span]:
    for call in _method_calls(module, 'mean', 'median', 'std', 'var', 'prod', 'skew', 'sem'):
        if 'numeric_only' not in _keywords(call) and _has_text_column(module, call.func.value, call):  # type: ignore[attr-defined]
            yield _span(call)


def _is_optional(module: Module, annotation: ast.expr) -> bool:
    is_none = lambda n: isinstance(n, ast.Constant) and n.value is None  # noqa: E731
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return is_none(annotation.left) or is_none(annotation.right)
    return isinstance(annotation, ast.Subscript) and module.dotted(annotation.value) == 'typing.Optional'


def pydantic_optional_required(module: Module) -> Iterator[Span]:
    """An `Optional` field without default that a constructor call in the same file leaves out."""
    required: Dict[str, List[str]] = {}
    for node in module.tree.body:  # type: ignore[attr-defined]
        if not (isinstance(node, ast.ClassDef) and [module.dotted(b) for b in node.bases] == ['pydantic.BaseModel']):
            continue
        # model configuration or aliases change which keywords are accepted
        if any(isinstance(item, ast.Assign) for item in node.body):
            continue
        required[node.name] = [item.target.id for item in node.body
                               if isinstance(item, ast.AnnAssign) and item.value is None
                               and isinstance(item.target, ast.Name) and _is_optional(module, item.annotation)]
    for call in module.calls():
        fields = required.get(call.func.id) if isinstance(call.func, ast.Name) else None
        if not fields or call.args or any(k.arg is None for k in call.keywords):
            continue
        if set(fields) - _keywords(call):
            yield _span(call)


def sqlalchemy_engine_execute(module: Module) -> Iterator[Span]:
    builders = ('sqlalchemy.create_engine', 'sqlalchemy.engine.create_engine')
    for call in _method_calls(module, 'execute'):
        if module.built_from(call.func.value, call) in builders:  # type: ignore[attr-defined]
            yield _span(call)


def yaml_load_without_loader(module: Module) -> Iterator[Span]:
    for call in module.calls():
        if (module.dotted(call.func) in ('yaml.load', 'yaml.load_all') and len(call.args) == 1
                and not isinstance(call.args[0], ast.Starred)
                and not any(k.arg in (None, 'Loader') for k in call.keywords)):
            yield _span(call)


def httpx_removed_arguments(module: Module) -> Iterator[Span]:
    clients = ('httpx.Client', 'httpx.AsyncClient')
    functions = tuple('httpx.' + n for n in ('get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'request', 'stream'))
    for call in module.calls():
        name = module.dotted(call.func)
        removed = {'app', 'proxies'} if name in clients else {'proxies'} if name in functions else set()
        if removed & _keywords(call):
            yield _span(call)


CHECKS: Dict[str, Callable[[Module], Iterator[Span]]] = {
    check.__name__: check for check in (
        elasticsearch_wildcard_delete, pandas_append, pandas_numeric_only, pydantic_optional_required,
        sqlalchemy_engine_execute, yaml_load_without_loader, httpx_removed_arguments)
}
