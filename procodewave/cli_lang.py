"""lang 명령: 언어 폴더의 규칙을 예시로 검증"""
import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import List

from procodewave.core.languages import LANGUAGES_DIR
from procodewave.tools import ensure_tool

# 글자 패턴이 못 잡는 것이 정상인 예시 (ruleid 윗줄에 표시)
_SEMGREP_ONLY = 'semgrep-only'
_ANNOTATION = re.compile(r'(?:#|//)\s*ruleid:\s*([\w.-]+)')
_LANGUAGE_ID = re.compile(r'^[a-z][a-z0-9-]*$')


def structure_problems(folder: Path) -> List[str]:
    """언어 폴더에 있어야 하는 것 중 빠진 항목"""
    problems = [f'{name} 없음' for name in ('language.json', 'rules.yml', 'examples') if not (folder / name).exists()]
    if (folder / 'examples').is_dir() and not any((folder / 'examples').iterdir()):
        problems.append('examples 가 비어 있음')
    return problems


def _create_language(language: str) -> int:
    if not _LANGUAGE_ID.match(language):
        print(f'언어 id 는 소문자·숫자·- 만 가능: {language}')
        return 2
    folder = LANGUAGES_DIR / language
    if folder.exists():
        print(f'이미 있음: {folder}')
        return 1
    (folder / 'examples').mkdir(parents=True)
    order = 1 + max((json.loads(path.read_text(encoding='utf-8'))['order']
                     for path in LANGUAGES_DIR.glob('*/language.json')), default=0)
    spec = {'order': order, 'extensions': [], 'markers': [], 'analyzers': ['generic'], 'fences': {}}
    (folder / 'language.json').write_text(json.dumps(spec, indent=2) + '\n', encoding='utf-8')
    (folder / 'rules.yml').write_text(
        '# 새 규칙은 severity: low 로 시작\nrules: []\n', encoding='utf-8')
    print(f'생성: {folder}\n할 일: language.json 의 extensions·fences, rules.yml, examples/ (ruleid·ok 각 2개 이상)'
          f' > pro-codewave lang test {language}')
    return 0


def missed_by_patterns(example: Path) -> List[str]:
    """semgrep 이 없을 때 대신 쓰는 글자 패턴이 놓치는 ruleid 줄"""
    rules = json.loads((LANGUAGES_DIR / 'generic' / 'patterns.json').read_text(encoding='utf-8'))['rules']
    patterns = {rule['rule_id']: re.compile(rule['pattern']) for rule in rules}
    lines = example.read_text(encoding='utf-8').splitlines()
    missed = []
    for index, line in enumerate(lines[:-1]):
        found = _ANNOTATION.search(line)
        if not found or found.group(1) not in patterns or (index and _SEMGREP_ONLY in lines[index - 1]):
            continue
        if not patterns[found.group(1)].search(lines[index + 1]):
            missed.append(f'{example}:{index + 2} 글자 패턴이 {found.group(1)} 를 놓침')
    return missed


def cmd_lang(args: argparse.Namespace) -> int:
    if args.lang_command == 'new':
        return _create_language(args.language)
    folders = [path.parent for path in sorted(LANGUAGES_DIR.glob('*/rules.yml'))
               if args.language in (None, path.parent.name)]
    if not folders:
        print(f'규칙이 있는 언어가 아님: {args.language}')
        return 2
    executable, reason = ensure_tool('semgrep', True)
    if not executable:
        print(reason)
        return 1
    failed = 0
    for folder in folders:
        for example in sorted((folder / 'examples').iterdir()):
            done = subprocess.run([str(executable), 'scan', '--test', '--metrics=off', '--config',
                                   str(folder / 'rules.yml'), str(example)],
                                  capture_output=True, text=True, errors='replace')
            problems = missed_by_patterns(example)
            if done.returncode != 0:
                problems.append((done.stdout + done.stderr).strip())
            print(f'{folder.name}/{example.name}: {"실패" if problems else "통과"}')
            for problem in problems:
                print(f'  {problem}')
            failed += bool(problems)
    return 1 if failed else 0
