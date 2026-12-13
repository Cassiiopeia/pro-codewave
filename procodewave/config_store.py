"""`config set|get|unset`: 설정 파일을 손으로 고치지 않고 명령으로 바꾼다.

YAML 은 해당 키의 줄만 고쳐 주석과 나머지 내용을 보존한다.
"""
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from .core.languages import DEFAULT_ANALYZERS
from .core import trust
from .core.profile import FAIL_ON_VALUES, PROFILE_FILENAMES, ProfileError
from .core.settings import user_config_path

LLM_ENGINES = ('api', 'claude-cli', 'codex-cli')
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
            raise ProfileError(f'값은 {" | ".join(values)} 중 하나여야 합니다: {text!r}')
        return value
    return parse


def _text(text: str) -> str:
    value = text.strip()
    if not value or '\n' in value:
        raise ProfileError('비어 있지 않은 한 줄 값이 필요합니다 (지우려면 config unset)')
    return value


def _url(text: str) -> str:
    value = _text(text)
    if not re.match(r'https?://[^\s]+$', value):
        raise ProfileError(f'http:// 또는 https:// 주소여야 합니다: {text!r}')
    return value


def _env_name(text: str) -> str:
    value = _text(text)
    # 키 값을 실수로 넣는 것 차단 (이름은 대문자·숫자·밑줄)
    if not re.match(r'[A-Z_][A-Z0-9_]{0,63}$', value):
        raise ProfileError('키 값이 아니라 환경 변수 "이름"을 넣으세요 (예: ANTHROPIC_API_KEY)')
    return value


def _positive_int(text: str) -> int:
    if not re.match(r'\s*[0-9]+\s*$', text) or int(text) <= 0:
        raise ProfileError(f'1 이상의 정수여야 합니다: {text!r}')
    return int(text)


def _items(text: str) -> List[str]:
    values = [v.strip() for v in text.split(',') if v.strip()]
    if not values:
        raise ProfileError('쉼표로 구분한 값이 하나 이상 필요합니다 (지우려면 config unset)')
    return list(dict.fromkeys(values))


def _analyzers(text: str) -> List[str]:
    from .analyzers import available_analyzers
    values = _items(text)
    known = sorted(available_analyzers())
    unknown = [v for v in values if v not in known]
    if unknown:
        raise ProfileError(f'알 수 없는 분석기: {", ".join(unknown)} (사용 가능: {", ".join(known)})')
    return values


class Key(NamedTuple):
    parse: Callable[[str], Any]
    default: Any
    help: str


KEYS: Dict[str, Key] = {
    'fail_on': Key(_choice(FAIL_ON_VALUES), 'none', ' | '.join(FAIL_ON_VALUES)),
    'base': Key(_text, '(자동 감지)', 'review 비교 대상 브랜치'),
    'profile': Key(_choice(('auto',) + tuple(DEFAULT_ANALYZERS)), 'auto', 'auto | ' + ' | '.join(DEFAULT_ANALYZERS)),
    'analyzers': Key(_analyzers, '(프로파일에 따름)', '쉼표로 구분한 분석기 목록'),
    'exclude': Key(_items, [], '쉼표로 구분한 glob 목록'),
    'llm.engine': Key(_choice(LLM_ENGINES), 'api', ' | '.join(LLM_ENGINES)),
    'llm.provider': Key(_choice(LLM_PROVIDERS), 'anthropic', ' | '.join(LLM_PROVIDERS)),
    'llm.model': Key(_text, '(제공자 기본)', '모델 이름'),
    'llm.base_url': Key(_url, '(제공자 기본)', 'API 주소'),
    'llm.api_key_env': Key(_env_name, '', 'API 키를 담은 환경 변수 이름'),
    'llm.max_diff_chars': Key(_positive_int, 120000, 'LLM 에 보낼 diff 최대 글자 수'),
}


def spec(key: str) -> Key:
    if key not in KEYS:
        raise ProfileError(f'알 수 없는 설정 키: {key} (`pro-codewave config keys` 로 확인)')
    return KEYS[key]


def require_user_scope(key: str, value: Any, is_global: bool) -> None:
    if not is_global and trust.is_user_only(key, value):
        raise ProfileError(f'`{key}` 는 저장소 설정에서 받지 않습니다. --global 을 붙이세요')


def require_regular_file(path: Path) -> None:
    """저장소 설정이 링크면 저장소 밖 파일(셸 설정 등)을 덮어쓸 수 있음."""
    if path.is_symlink():
        raise ProfileError(f'{path.name} 이 심볼릭 링크라 쓰지 않습니다')


def target_path(repo_root: Optional[Path], is_global: bool) -> Path:
    if is_global:
        return user_config_path()
    for name in PROFILE_FILENAMES:
        if (Path(repo_root) / name).is_file():
            return Path(repo_root) / name
    return Path(repo_root) / ('.pro-codewave.yml' if _yaml() else '.pro-codewave.json')


# ---------------------------------------------------------------- JSON

def _edit_json(text: str, key: str, value: Any, label: str) -> str:
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as error:
        raise ProfileError(f'{label}: JSON 구문 오류: {error}')
    if not isinstance(data, dict):
        raise ProfileError(f'{label}: 최상위는 매핑이어야 합니다')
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


# ---------------------------------------------------------------- YAML

def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(' '))


def _is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith('#')


def _find(lines: List[str], name: str, start: int, end: int, indent: int) -> Optional[int]:
    pattern = re.compile(' ' * indent + re.escape(name) + r'\s*:(\s|$)')
    return next((i for i in range(start, end) if pattern.match(lines[i])), None)


def _block_end(lines: List[str], start: int) -> int:
    """`start` 키의 값이 끝나는 위치. 뒤따르는 빈 줄·주석은 포함하지 않는다."""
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
    # JSON 표기는 YAML flow 표기로도 유효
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
            raise ProfileError(f'{label}: `{parents[0]}` 가 한 줄 표기라 명령으로 고칠 수 없습니다. 블록 표기로 바꾸세요')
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


# ---------------------------------------------------------------- 읽기·쓰기

def write_value(path: Path, key: str, value: Any) -> bool:
    """value=None 이면 삭제. 파일이 바뀌었으면 True."""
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
            raise ProfileError(f'{path.name} 을 고치려면 pyyaml 이 필요합니다: python -m pip install pyyaml')
        after = _edit_yaml(before or 'version: 1\n', key, value, path.name)
        try:
            parsed = yaml.safe_load(after) or {}
        except yaml.YAMLError as error:
            raise ProfileError(f'{path.name}: 고친 결과가 올바른 YAML 이 아니어서 저장하지 않았습니다: {error}')
        node: Any = parsed
        for name in key.split('.'):
            node = node.get(name) if isinstance(node, dict) else None
        if node != value:
            raise ProfileError(f'{path.name}: 이 파일 형식에서는 `{key}` 를 안전하게 고칠 수 없어 저장하지 않았습니다')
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
