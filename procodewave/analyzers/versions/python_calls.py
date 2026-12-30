"""Python call sites whose behaviour changed. Parsed only, never imported or run."""
from __future__ import annotations

import ast
import warnings
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

Span = Tuple[int, int]  # first and last line that make the problem
Loader = Callable[[str], Optional['Module']]  # repository relative path > parsed file, None when absent
_MAXIMUM_HOPS = 3  # a name re-exported through package __init__ files
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_SCOPES = _FUNCTIONS + (ast.ClassDef, ast.Module)
# methods and indexers after which a DataFrame or an Engine is still one
_KEEPS_TYPE = {'append', 'assign', 'astype', 'copy', 'drop', 'drop_duplicates', 'dropna', 'execution_options',
               'fillna', 'join', 'loc', 'iloc', 'merge', 'rename', 'reset_index', 'set_index', 'sort_index', 'sort_values'}
# code under these expects the failure, so it is not reported
_EXPECTING = {'raises', 'assertRaises', 'assertRaisesRegex', 'suppress', 'warns', 'deprecated_call'}
_SKIPPING = {'skip', 'skipif', 'skipIf', 'skipUnless', 'xfail'}
_CATCH_ALL = {'Exception', 'BaseException'}


def _last_name(node: Optional[ast.AST]) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ''


def _asks_for_version(test: ast.expr) -> bool:
    """`if pd.__version__ < "2":`, `if hasattr(df, "append"):` and the like."""
    for node in ast.walk(test):
        name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ''
        if name in ('hasattr', 'getattr') or 'version' in name.lower():
            return True
    return False


class Module:
    """One parsed file: import aliases and what each local name was built from."""

    def __init__(self, source: str, path: str = '', load: Optional[Loader] = None) -> None:
        self.path, self.load = path, load
        with warnings.catch_warnings():  # the reviewed code's own escape warnings are not ours to print
            warnings.simplefilter('ignore')
            self.tree = ast.parse(source)
        self.imports: Dict[str, str] = {}
        self.scope_of: Dict[ast.AST, ast.AST] = {}
        self.parent_of: Dict[ast.AST, ast.AST] = {}
        self.values: Dict[Tuple[ast.AST, str], List[Optional[ast.expr]]] = {}
        self._ambiguous: Set[str] = set()
        self._index(self.tree, self.tree)

    def _index(self, node: ast.AST, scope: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            self.scope_of[child] = scope
            self.parent_of[child] = node
            self._record(child, scope)
            self._index(child, child if isinstance(child, _SCOPES) else scope)

    def _record(self, node: ast.AST, scope: ast.AST) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split('.')[0]
                self._import(bound, alias.name if alias.asname else bound)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                # a relative import is some other module of this project
                self._import(alias.asname or alias.name, f'{"." * node.level}{node.module or ""}.{alias.name}')
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                self._bind(scope, target, node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            self._bind(scope, node.target, node.value)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            self._bind(scope, node.optional_vars, node.context_expr)
        elif isinstance(node, ast.arg):
            self._add(scope, node.arg, None)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self._add(scope, node.name, None)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            self._add(scope, node.name, None)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            self._ambiguous.update(node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            # every other way to set a name (for, +=, :=, unpacking) makes it unknown
            parent = self.parent_of.get(node)
            if not isinstance(parent, (ast.Assign, ast.AnnAssign, ast.withitem)):
                self._add(scope, node.id, None)

    def _import(self, bound: str, target: str) -> None:
        # `try: from pydantic.v1 import X / except: from pydantic import X` could be either
        if self.imports.setdefault(bound, target) != target:
            self._ambiguous.add(bound)

    def _add(self, scope: ast.AST, name: str, value: Optional[ast.expr]) -> None:
        self.values.setdefault((scope, name), []).append(value)

    def _bind(self, scope: ast.AST, target: ast.AST, value: Optional[ast.expr]) -> None:
        if isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
            for item in getattr(target, 'elts', [getattr(target, 'value', None)]):
                self._bind(scope, item, None)
            return
        name = self._key(target)
        if name and not self._is_update(name, value):
            self._add(self._class_of(scope) if '.' in name else scope, name, value)

    def _class_of(self, scope: ast.AST) -> ast.AST:
        """`self.x` is shared by the methods of one class."""
        while not isinstance(scope, (ast.ClassDef, ast.Module)):
            scope = self.scope_of.get(scope, self.tree)
        return scope

    def _is_update(self, name: str, value: Optional[ast.expr]) -> bool:
        """`df = df.append(row)` or `df = df.loc[mask]`: the name keeps what it was built from."""
        steps = 0
        while isinstance(value, (ast.Call, ast.Attribute, ast.Subscript)):
            if self._key(value) == name:
                return steps > 0
            if isinstance(value, ast.Call):
                value = value.func
                continue
            if isinstance(value, ast.Attribute) and value.attr not in _KEEPS_TYPE:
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

    def lookup(self, name: str, at: ast.AST) -> Optional[List[Optional[ast.expr]]]:
        """Bindings of the nearest scope that sets the name, the way Python resolves it."""
        scope = self.scope_of.get(at, self.tree)
        if '.' in name:
            return self.values.get((self._class_of(scope), name), [None])
        innermost = scope
        while True:
            # a class body is not visible from the functions inside it
            if scope is innermost or not isinstance(scope, ast.ClassDef):
                found = self.values.get((scope, name))
                if found is not None:
                    return found
            if scope is self.tree:
                return None
            scope = self.scope_of.get(scope, self.tree)

    def value_of(self, node: ast.expr, at: ast.AST) -> Optional[ast.expr]:
        """The single expression a name holds; None when reassigned, a parameter or unknown."""
        name = self._key(node)
        if not name or name in self._ambiguous:
            return None
        found = self.lookup(name, at)
        return found[0] if found and len(found) == 1 else None

    def dotted(self, node: ast.AST) -> str:
        """`pd.DataFrame` -> `pandas.DataFrame`; '' when the root is not an imported name."""
        if isinstance(node, ast.Attribute):
            root = self.dotted(node.value)
            return f'{root}.{node.attr}' if root else ''
        if isinstance(node, ast.Name) and node.id not in self._ambiguous and self.lookup(node.id, node) is None:
            return self.imports.get(node.id, '')
        return ''

    def is_expected(self, node: ast.AST, errors: Set[str]) -> bool:
        """The code already allows for the failure: it is tested for, caught, or guarded by a version check."""
        child = node
        while child in self.parent_of:
            parent = self.parent_of[child]
            if isinstance(parent, (ast.With, ast.AsyncWith)):
                if any(_last_name(item.context_expr) in _EXPECTING for item in parent.items):
                    return True
            elif isinstance(parent, ast.Try) and child in parent.body:
                if any(self._catches(handler, errors) for handler in parent.handlers):
                    return True
            elif isinstance(parent, (ast.If, ast.IfExp, ast.While)) and child is not parent.test:
                if _asks_for_version(parent.test):
                    return True
            elif isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if any(_last_name(decorator) in _SKIPPING for decorator in parent.decorator_list):
                    return True
            child = parent
        return False

    @staticmethod
    def _catches(handler: ast.ExceptHandler, errors: Set[str]) -> bool:
        # a handler that raises again does not make the failure go away
        if any(isinstance(statement, ast.Raise) for statement in handler.body):
            return False
        if handler.type is None:
            return True
        types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        return any(_last_name(kind) in errors | _CATCH_ALL for kind in types)

    def built_from(self, node: ast.expr, at: ast.AST, hops: int = 0) -> str:
        """The callable that made the object, in this file or in the repository file it is imported from."""
        value = self.value_of(node, at)
        if isinstance(value, ast.Call):
            return self.dotted(value.func)
        other, name = self.find_definition(node)
        if other is None or hops >= _MAXIMUM_HOPS:
            return ''
        return other.built_from(ast.Name(id=name, ctx=ast.Load()), other.tree, hops + 1)

    def find_definition(self, node: ast.expr) -> Tuple[Optional['Module'], str]:
        """`from app.db import engine` > (app/db.py, 'engine'). None unless exactly one repository file fits."""
        target = self.dotted(node) if self.load else ''
        level = len(target) - len(target.lstrip('.'))
        parts = target.lstrip('.').split('.')
        if len(parts) < 2:
            return None, ''
        folders = self.path.split('/')[:-1]
        if level:
            if level - 1 > len(folders):
                return None, ''
            roots = [folders[:len(folders) - (level - 1)]]
        else:
            # the repository root, a src layout, or any folder above the importing file
            roots = [folders[:depth] for depth in range(len(folders) + 1)] + [['src']]
        module_path, name = '/'.join(parts[:-1]), parts[-1]
        found = {}
        for root in roots:
            for tail in (module_path + '.py', module_path + '/__init__.py'):
                candidate = '/'.join(root + [tail])
                other = self.load(candidate) if candidate != self.path else None
                if other is not None:
                    found[candidate] = other
        return (next(iter(found.values())), name) if len(found) == 1 else (None, '')

    def reads_version_of(self, module_name: str, distribution: str) -> bool:
        """The file asks which version is installed, so it may behave differently on each. Stay silent."""
        roots = {name for name, target in self.imports.items()
                 if target == module_name or target.startswith(module_name + '.')}
        if any(target in (f'{module_name}.__version__', f'{module_name}.VERSION') for target in self.imports.values()):
            return True
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Attribute) and node.attr in ('__version__', 'VERSION'):
                root: ast.AST = node.value
                while isinstance(root, ast.Attribute):
                    root = root.value
                if isinstance(root, ast.Name) and root.id in roots:
                    return True
            elif isinstance(node, ast.Call) and _last_name(node.func) in ('version', 'get_distribution') and node.args:
                asked = node.args[0]
                if isinstance(asked, ast.Constant) and isinstance(asked.value, str) \
                        and asked.value.lower() in (module_name, distribution):
                    return True
        return False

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


def _keywords(call: ast.Call) -> Set[str]:
    return {keyword.arg for keyword in call.keywords if keyword.arg}


def _method_calls(module: Module, *names: str) -> Iterator[ast.Call]:
    return (c for c in module.calls() if isinstance(c.func, ast.Attribute) and c.func.attr in names)


def elasticsearch_wildcard_delete(module: Module) -> Iterator[ast.Call]:
    clients = ('elasticsearch.Elasticsearch', 'elasticsearch.AsyncElasticsearch')
    for call in _method_calls(module, 'delete'):
        indices = call.func.value  # type: ignore[attr-defined]
        if not (isinstance(indices, ast.Attribute) and indices.attr == 'indices'
                and module.built_from(indices.value, call) in clients):
            continue
        index = next((k.value for k in call.keywords if k.arg == 'index'), call.args[0] if call.args else None)
        parts = module.literal_parts(index, call)
        if any('*' in part for part in parts) or parts == ['_all']:
            yield call


# the pandas callables that return one DataFrame or Series (read_html returns a list)
_PANDAS_MAKERS = {'pandas.' + name for name in (
    'DataFrame', 'Series', 'read_csv', 'read_table', 'read_fwf', 'read_excel', 'read_json', 'read_parquet',
    'read_feather', 'read_orc', 'read_sql', 'read_sql_query', 'read_sql_table')}


def _is_pandas_object(module: Module, node: ast.expr, at: ast.AST) -> bool:
    value = module.value_of(node, at)
    if not (isinstance(value, ast.Call) and module.dotted(value.func) in _PANDAS_MAKERS):
        return False
    # these arguments turn the result into a reader or a dict of frames
    if _keywords(value) & {'chunksize', 'iterator'}:
        return False
    sheet = next((k.value for k in value.keywords if k.arg == 'sheet_name'), None)
    return sheet is None or (isinstance(sheet, ast.Constant) and isinstance(sheet.value, (str, int)))


def pandas_append(module: Module) -> Iterator[ast.Call]:
    for call in _method_calls(module, 'append'):
        if _is_pandas_object(module, call.func.value, call):  # type: ignore[attr-defined]
            yield call


def _is_optional(module: Module, annotation: ast.expr) -> bool:
    is_none = lambda n: isinstance(n, ast.Constant) and n.value is None  # noqa: E731
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return is_none(annotation.left) or is_none(annotation.right)
    return isinstance(annotation, ast.Subscript) and module.dotted(annotation.value) == 'typing.Optional'


def _required_optionals(module: Module) -> Dict[str, List[str]]:
    """BaseModel subclasses of a file > their `Optional` fields without default."""
    required: Dict[str, List[str]] = {}
    for node in module.tree.body:  # type: ignore[attr-defined]
        if not (isinstance(node, ast.ClassDef) and [module.dotted(b) for b in node.bases] == ['pydantic.BaseModel']):
            continue
        # validators, __init__, configuration and aliases can all fill a field or rename it
        if node.decorator_list or node.keywords or not all(
                isinstance(item, (ast.AnnAssign, ast.Pass)) or
                (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)) for item in node.body):
            continue
        # a second binding of the class name means the name may be something else
        if module.values.get((module.tree, node.name)) == [None]:
            required[node.name] = [item.target.id for item in node.body
                                   if isinstance(item, ast.AnnAssign) and item.value is None
                                   and isinstance(item.target, ast.Name) and _is_optional(module, item.annotation)]
    return required


def _fields_of_called_model(module: Module, call: ast.Call, local: Dict[str, List[str]]) -> List[str]:
    """The model may be defined here or imported from another repository file."""
    if isinstance(call.func, ast.Name):
        bindings = module.lookup(call.func.id, call)
        if bindings is not None:
            is_class = bindings == [None] and bindings is module.lookup(call.func.id, module.tree)
            return local.get(call.func.id, []) if is_class else []
    other, name = module.find_definition(call.func)
    return _required_optionals(other).get(name, []) if other else []


def pydantic_optional_required(module: Module) -> Iterator[ast.Call]:
    """An `Optional` field without default that a constructor call leaves out."""
    local = _required_optionals(module)
    for call in module.calls():
        if call.args or any(k.arg is None for k in call.keywords):
            continue
        fields = _fields_of_called_model(module, call, local)
        if fields and set(fields) - _keywords(call):
            yield call


def sqlalchemy_engine_execute(module: Module) -> Iterator[ast.Call]:
    builders = ('sqlalchemy.create_engine', 'sqlalchemy.engine.create_engine')
    for call in _method_calls(module, 'execute'):
        engine = call.func.value  # type: ignore[attr-defined]
        # Flask-SQLAlchemy hands out a real Engine as `db.engine`
        is_flask_engine = (isinstance(engine, ast.Attribute) and engine.attr == 'engine'
                           and module.built_from(engine.value, call) == 'flask_sqlalchemy.SQLAlchemy')
        if is_flask_engine or module.built_from(engine, call) in builders:
            yield call


def yaml_load_without_loader(module: Module) -> Iterator[ast.Call]:
    for call in module.calls():
        if (module.dotted(call.func) in ('yaml.load', 'yaml.load_all') and len(call.args) == 1
                and not isinstance(call.args[0], ast.Starred)
                and not any(k.arg in (None, 'Loader') for k in call.keywords)):
            yield call


def httpx_removed_arguments(module: Module) -> Iterator[ast.Call]:
    clients = ('httpx.Client', 'httpx.AsyncClient')
    functions = tuple('httpx.' + n for n in ('get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'request', 'stream'))
    for call in module.calls():
        name = module.dotted(call.func)
        removed = {'app', 'proxies'} if name in clients else {'proxies'} if name in functions else set()
        if removed & _keywords(call):
            yield call


_Check = Callable[[Module], Iterator[ast.Call]]
# check: (import name, package name, errors that make a surrounding `except` mean the failure is handled)
CHECKS: Dict[str, Tuple[_Check, str, str, Set[str]]] = {
    check.__name__: (check, module_name, distribution, errors) for check, module_name, distribution, errors in (
        (elasticsearch_wildcard_delete, 'elasticsearch', 'elasticsearch',
         {'ApiError', 'BadRequestError', 'RequestError', 'TransportError', 'ElasticsearchException'}),
        (pandas_append, 'pandas', 'pandas', {'AttributeError'}),
        (pydantic_optional_required, 'pydantic', 'pydantic', {'ValidationError', 'ValueError'}),
        (sqlalchemy_engine_execute, 'sqlalchemy', 'sqlalchemy', {'AttributeError'}),
        (yaml_load_without_loader, 'yaml', 'pyyaml', {'TypeError'}),
        (httpx_removed_arguments, 'httpx', 'httpx', {'TypeError'}))
}


def find_broken_calls(module: Module, name: str) -> Iterator[Span]:
    check, module_name, distribution, errors = CHECKS[name]
    if module.reads_version_of(module_name, distribution):
        return
    for call in check(module):
        if not module.is_expected(call, errors):
            yield call.lineno, getattr(call, 'end_lineno', None) or call.lineno
