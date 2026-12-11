"""내장 semgrep 규칙: 변경 파일만 임시 폴더에 펼쳐 검사, 추가된 줄의 결과만 보고"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

from procodewave.core.diffutil import parse_diff
from procodewave.core.finding import Finding
from procodewave.core.languages import LANGUAGES_DIR
from procodewave.tools import ensure_tool

from .base import Analyzer, AnalyzerContext, AnalyzerSkipped
from .generic import PATTERN_RULES

_RULE_ID = re.compile(r'^\s*-\s+id:\s*([\w.-]+)', re.M)
_TIMEOUT_SECONDS = 600
IGNORE_MARKER = 'pro-codewave:ignore'


def _rule_packs() -> List[Tuple[Path, Tuple[str, ...], List[str]]]:
    """(rules.yml, 대상 확장자, rule_id 목록)"""
    packs = []
    for path in sorted(LANGUAGES_DIR.glob('*/rules.yml')):
        spec = json.loads((path.parent / 'language.json').read_text(encoding='utf-8'))
        packs.append((path, tuple(spec['extensions']), _RULE_ID.findall(path.read_text(encoding='utf-8'))))
    return packs


def _read_target(ctx: AnalyzerContext, path: str) -> bytes:
    """검토 대상 시점의 원본 바이트 (staged 는 index). 줄 번호가 git 과 같아야 함"""
    revision = '' if ctx.target_label == 'staged' else ctx.commit_hash
    if revision is not None:
        shown = subprocess.run(['git', '-C', str(ctx.repo_root), 'cat-file', 'blob', f'{revision}:{path}'],
                               capture_output=True)
        return shown.stdout if shown.returncode == 0 else b''
    try:
        return (ctx.repo_root / path).read_bytes()
    except OSError:
        return b''


def _materialize(ctx: AnalyzerContext, paths: List[str], folder: Path) -> Dict[str, List[str]]:
    written = {}
    # 빈 ignore 파일: semgrep 기본 제외(tests/ 등) 해제
    (folder / '.semgrepignore').write_text('', encoding='utf-8')
    for path in paths:
        target = folder / path
        if '..' in Path(path).parts or target.name == '.semgrepignore':
            continue
        content = _read_target(ctx, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        # '\n' 으로만 나눔 (\f, U+2028 은 git 기준으로 줄바꿈이 아님)
        written[path] = content.decode('utf-8', errors='replace').split('\n')
    return written


def _scan(executable: Path, rule_files: List[Path], folder: Path, timeout: int) -> dict:
    command = [str(executable), 'scan', '--json', '--quiet', '--metrics=off', '--disable-version-check',
               '--no-git-ignore',
               '--disable-nosem']
    for rule_file in rule_files:
        command += ['--config', str(rule_file)]
    environment = dict(os.environ, SEMGREP_ENABLE_VERSION_CHECK='0',
                       PATH=str(executable.parent) + os.pathsep + os.environ.get('PATH', ''))
    try:
        done = subprocess.run(command + ['.'], cwd=str(folder), env=environment, capture_output=True,
                              text=True, encoding='utf-8', errors='replace', timeout=timeout)
        return json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise AnalyzerSkipped(f'semgrep 실행 실패, 글자 패턴 검사로 대체: {type(error).__name__}')


def _report_line(rule_id: str, numbers: List[int], added: Dict[int, str]) -> int:
    """여러 줄 결과(체인·구조체)는 글자 패턴이 맞는 줄, 없으면 첫 추가 줄"""
    pattern = next((rule[3] for rule in PATTERN_RULES if rule[0] == rule_id), None)
    matched = [number for number in numbers if pattern and pattern.search(added[number])]
    return (matched or numbers or [0])[0]


class SemgrepRulesAnalyzer(Analyzer):
    name = 'rules'

    def run(self, ctx: AnalyzerContext) -> List[Finding]:
        # 대상 확장자 파일이 없으면 설치도 하지 않음
        packs = _rule_packs()
        extensions = tuple(extension for _, found, _ in packs for extension in found)
        added = {item.path: dict(item.added) for item in parse_diff(ctx.diff_text)
                 if not item.deleted and item.added and item.path.lower().endswith(extensions)}
        if not added:
            return []
        executable, reason = ensure_tool('semgrep')
        if not executable:
            raise AnalyzerSkipped(f'{reason} — 글자 패턴 검사로 대체')
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            written = _materialize(ctx, sorted(added), folder)
            used = [pack for pack in packs if any(path.lower().endswith(pack[1]) for path in written)]
            data = _scan(executable, [pack[0] for pack in used], folder,
                         int(ctx.options.get('timeout') or _TIMEOUT_SECONDS))
        rule_ids = {rule_id for _, _, ids in used for rule_id in ids}
        findings = [finding for result in data.get('results') or []
                    for finding in self._to_findings(result, rule_ids, added, written, ctx.is_repo_trusted)]
        # 변환까지 끝난 뒤에 글자 패턴 제외 (중간에 실패하면 패턴 검사가 대신함)
        self._mark_covered(ctx, data, used)
        return findings

    @staticmethod
    def _mark_covered(ctx: AnalyzerContext, data: dict, packs: list) -> None:
        """파싱까지 성공한 (파일, rule_id) 만 글자 패턴 검사에서 제외"""
        failed = {str(error.get('path') or '').replace('\\', '/') for error in data.get('errors') or []}
        for scanned in (data.get('paths') or {}).get('scanned') or []:
            path = scanned.replace('\\', '/')
            if path in failed:
                continue
            for _, extensions, ids in packs:
                if path.lower().endswith(extensions):
                    ctx.covered.update((path, rule_id) for rule_id in ids)

    def _to_findings(self, result: dict, rule_ids: set, added: dict, written: dict,
                     is_repo_trusted: bool) -> List[Finding]:
        path = str(result.get('path') or '').replace('\\', '/')
        # check_id 에는 설정 파일 경로가 접두사로 붙음
        check_id = str(result.get('check_id') or '')
        rule_id = next((one for one in rule_ids if check_id == one or check_id.endswith('.' + one)), check_id)
        start, end = result['start']['line'], result['end']['line']
        line = _report_line(rule_id, [number for number in range(start, end + 1) if number in added.get(path, {})],
                            added.get(path, {}))
        if not line or (is_repo_trusted and IGNORE_MARKER in added[path][line]):
            return []
        extra = result.get('extra') or {}
        metadata = extra.get('metadata') or {}
        return [Finding(rule_id=rule_id, severity=metadata.get('severity', 'medium'),
                        category=metadata.get('category', 'defect'), file=path, line=line,
                        message=str(extra.get('message') or '').strip(),
                        evidence=written[path][line - 1].strip()[:200], analyzer=self.name)]
