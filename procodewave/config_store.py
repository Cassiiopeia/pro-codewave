"""`config set|get|unset`: change config files with a command instead of editing them by hand.

In YAML only the lines of that key are changed, so comments and everything else survive.
"""
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from .i18n import N_, available_languages, t
from .core.languages import DEFAULT_ANALYZERS
from .core import trust
from .core.profile import FAIL_ON_VALUES, PROFILE_FILENAMES, ProfileError
from .core.settings import user_config_path
from .engine_table import API_ENGINE, CLI_EFFORTS, ENGINES
from .llm_cli import CLI_REASONING_EFFORT

LLM_ENGINES = tuple(ENGINES)
LLM_PROVIDERS = ('anthropic', 'openai', 'none')


def _yaml():
    try:
        import yaml  # type: ignore
    except ImportError:
        return None
    return yaml


def _choice(values) -> Callable[[str], str]:
    def parse(text: str) -> str:
        value = text.strip().lower()
        if value not in values:
            raise ProfileError(t('Value must be one of {choices}: {value}', choices=' | '.join(values), value=repr(text)))
        return value
    return parse


def _text(text: str) -> str:
    value = text.strip()
    if not value or '\n' in value:
        raise ProfileError(t('A non-empty single-line value is required (use config unset to remove it)'))
    return value


def _url(text: str) -> str:
    value = _text(text)
    if not re.match(r'https?://[^\s]+$', value):
        raise ProfileError(t('Must be an http:// or https:// URL: {value}', value=repr(text)))
    return value


def _env_name(text: str) -> str:
    value = _text(text)
    # blocks pasting the key itself by mistake (names are uppercase letters, digits, underscores)
    if not re.match(r'[A-Z_][A-Z0-9_]{0,63}$', value):
        raise ProfileError(t('Enter the NAME of an environment variable, not the key itself (e.g. ANTHROPIC_API_KEY)'))
    return value


def _positive_int(text: str) -> int:
    if not re.match(r'\s*[0-9]+\s*$', text) or int(text) <= 0:
        raise ProfileError(t('Must be an integer of 1 or more: {value}', value=repr(text)))
    return int(text)


def _items(text: str) -> List[str]:
    values = [v.strip() for v in text.split(',') if v.strip()]
    if not values:
        raise ProfileError(t('At least one comma-separated value is required (use config unset to remove it)'))
    return list(dict.fromkeys(values))


def _analyzers(text: str) -> List[str]:
    from .analyzers import available_analyzers
    values = _items(text)
    known = sorted(available_analyzers())
    unknown = [v for v in values if v not in known]
    if unknown:
        raise ProfileError(t('Unknown analyzer: {names} (available: {known})',
                             names=', '.join(unknown), known=', '.join(known)))
    return values


def _flag(value: str) -> bool:
    return _choice(('true', 'false'))(value) == 'true'


class Key(NamedTuple):
    parse: Callable[[str], Any]
    default: Any
    help: str


KEYS: Dict[str, Key] = {
    'fail_on': Key(_choice(FAIL_ON_VALUES), 'none', ' | '.join(FAIL_ON_VALUES)),
    'base': Key(_text, N_('(auto-detect)'), N_('base branch for review')),
    'profile': Key(_choice(('auto',) + tuple(DEFAULT_ANALYZERS)), 'auto', 'auto | ' + ' | '.join(DEFAULT_ANALYZERS)),
    'analyzers': Key(_analyzers, N_('(from the profile)'), N_('comma-separated analyzer list')),
    'exclude': Key(_items, [], N_('comma-separated glob list')),
    'llm.engine': Key(_choice(LLM_ENGINES), API_ENGINE, ' | '.join(LLM_ENGINES)),
    'llm.provider': Key(_choice(LLM_PROVIDERS), 'anthropic', ' | '.join(LLM_PROVIDERS)),
    'llm.model': Key(_text, N_('(provider default)'), N_('model name')),
    'llm.effort': Key(_choice(CLI_EFFORTS), CLI_REASONING_EFFORT, ' | '.join(CLI_EFFORTS)),
    'llm.read_code': Key(_flag, False, N_('claude-cli reads a masked copy of the code itself: true | false')),
    'llm.base_url': Key(_url, N_('(provider default)'), N_('API URL')),
    'llm.api_key_env': Key(_env_name, '', N_('name of the environment variable holding the API key')),
    'llm.max_diff_chars': Key(_positive_int, 120000, N_('maximum diff characters sent to the LLM')),
    'lang': Key(_choice(available_languages()), 'en', ' | '.join(available_languages())),
}


def spec(key: str) -> Key:
    if key not in KEYS:
        raise ProfileError(t('Unknown setting key: {key} (see `pro-codewave config keys`)', key=key))
    return KEYS[key]


def require_user_scope(key: str, value: Any, is_global: bool) -> None:
    if not is_global and trust.is_user_only(key, value):
        raise ProfileError(t('`{key}` is not accepted from the repository config. Add --global', key=key))


def require_regular_file(path: Path) -> None:
    """A linked repository config could overwrite a file outside it (shell profile etc.)."""
    if path.is_symlink():
        raise ProfileError(t('{name} is a symbolic link and is not written', name=path.name))


def target_path(repo_root: Optional[Path], is_global: bool) -> Path:
    if is_global:
        return user_config_path()
    for name in PROFILE_FILENAMES:
        if (Path(repo_root) / name).is_file():
            return Path(repo_root) / name
    return Path(repo_root) / ('.pro-codewave.yml' if _yaml() else '.pro-codewave.json')


# JSON config files

def _edit_json(text: str, key: str, value: Any, label: str) -> str:
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as error:
        raise ProfileError(t('{label}: JSON syntax error: {error}', label=label, error=error))
    if not isinstance(data, dict):
        raise ProfileError(t('{label}: the top level must be a mapping', label=label))
    *parents, leaf = key.split('.')
    node = data
    for name in parents:
        if not isinstance(node.get(name), dict):
            node[name] = {}
        node = node[name]
    if value is None:
        node.pop(leaf, None)
        if parents and not node:
            data.pop(parents[0], None)
    else:
        node[leaf] = value
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'


# YAML config files

def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(' '))


def _is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith('#')


def _find(lines: List[str], name: str, start: int, end: int, indent: int) -> Optional[int]:
    pattern = re.compile(' ' * indent + re.escape(name) + r'\s*:(\s|$)')
    return next((i for i in range(start, end) if pattern.match(lines[i])), None)


def _block_end(lines: List[str], start: int) -> int:
    """Where the value of the `start` key ends, excluding trailing blank lines and comments."""
    indent = _indent(lines[start])
    end = start + 1
    for i in range(start + 1, len(lines)):
        if not _is_content(lines[i]):
            continue
        is_same_level_item = _indent(lines[i]) == indent and lines[i].lstrip().startswith('- ')
        if _indent(lines[i]) <= indent and not is_same_level_item:
            break
        end = i + 1
    return end


def _render(value: Any) -> str:
    # JSON notation is also valid YAML flow notation
    return json.dumps(value, ensure_ascii=False)


def _edit_yaml(text: str, key: str, value: Any, label: str) -> str:
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines()
    *parents, leaf = key.split('.')
    start, end, indent = 0, len(lines), 0
    if parents:
        at = _find(lines, parents[0], 0, len(lines), 0)
        if at is None:
            if value is None:
                return text
            lines.append(f'{parents[0]}:')
            at = len(lines) - 1
        inline = lines[at].split(':', 1)[1].split('#')[0].strip()
        if inline not in ('', '{}', 'null', '~'):
            raise ProfileError(t('{label}: `{key}` is written on one line and cannot be edited by command. '
                                 'Change it to block style', label=label, key=parents[0]))
        if inline:
            lines[at] = f'{parents[0]}:'
        start, end = at + 1, _block_end(lines, at)
        children = [_indent(lines[i]) for i in range(start, end) if _is_content(lines[i])]
        indent = children[0] if children else 2
    found = _find(lines, leaf, start, end, indent)
    if value is None:
        if found is None:
            return text
        del lines[found:_block_end(lines, found)]
        if parents and not any(_is_content(x) for x in lines[start:_block_end(lines, start - 1)]):
            del lines[start - 1]
    else:
        new = ' ' * indent + f'{leaf}: {_render(value)}'
        if found is None:
            lines.insert(end, new)
        else:
            comment = re.search(r'\s+#[^\'"\]\}]*$', lines[found])
            lines[found:_block_end(lines, found)] = [new + (comment.group(0) if comment else '')]
    return newline.join(lines) + newline if lines else ''


# Reading and writing config files

def write_value(path: Path, key: str, value: Any) -> bool:
    """value=None deletes. True when the file changed."""
    before = ''
    if path.is_file():
        with path.open(encoding='utf-8-sig', newline='') as handle:
            before = handle.read()
    elif value is None:
        return False
    if path.suffix.lower() == '.json':
        after = _edit_json(before, key, value, path.name)
    else:
        yaml = _yaml()
        if yaml is None:
            raise ProfileError(t('pyyaml is required to edit {name}: python -m pip install pyyaml', name=path.name))
        after = _edit_yaml(before or 'version: 1\n', key, value, path.name)
        try:
            parsed = yaml.safe_load(after) or {}
        except yaml.YAMLError as error:
            raise ProfileError(t('{name}: not saved because the edited result is not valid YAML: {error}',
                                 name=path.name, error=error))
        node: Any = parsed
        for name in key.split('.'):
            node = node.get(name) if isinstance(node, dict) else None
        if node != value:
            raise ProfileError(t('{name}: not saved because `{key}` cannot be edited safely in this file layout',
                                 name=path.name, key=key))
    if after == before:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as handle:
        handle.write(after)
    return True


def lookup(settings: Dict[str, Any], key: str) -> Any:
    node: Any = settings
    for name in key.split('.'):
        node = node.get(name) if isinstance(node, dict) else None
    return node
