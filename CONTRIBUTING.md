# Contributing

## 개발 환경
```bash
python -m pip install -e ".[yaml]"
```
Python 3.9+ / Node 18+ (npm 래퍼 확인용).

## 테스트
```bash
python -m unittest discover -s tests
node bin/pro-codewave.js doctor
```

## 커밋 스타일
Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`). 본문은 한국어 가능.

## 언어 추가
`pro-codewave lang new <id>` 로 `procodewave/languages/<id>/` 폴더를 만들고 채웁니다.

| 파일 | 내용 |
|:--|:--|
| `language.json` | 확장자, 빌드 파일, 분석기, 코드블록 언어, `order` |
| `rules.yml` | semgrep 규칙 (`metadata.severity` · `metadata.category`) |
| `examples/` | `ruleid:` / `ok:` 표시가 있는 예시 (규칙마다 각각 2개 이상) |

- 새 규칙은 "낮음"으로 시작합니다.
- 글자 패턴(`languages/generic/patterns.json`)과 같은 `rule_id` 를 쓰면 semgrep 이 있을 때 대신합니다.
  글자 패턴이 못 잡는 예시는 `ruleid:` 윗줄에 `semgrep-only` 를 적습니다.
- 확인: `pro-codewave lang test <id>` 와 `python -m unittest discover -s tests`
- 규칙을 바꾸면 `python scripts/corpus_check.py` 로 지적 수를 비교하고, 의도한 변화면 `--update` 후 README 표를 맞춥니다.
- 외부 린터가 있으면 `procodewave/tools.py` 에 고정 버전, `procodewave/analyzers/presets.py` 에 실행 설정

## 분석기 추가
1. `procodewave/analyzers/<name>.py` 한 파일에 `Analyzer` 인터페이스(`procodewave/core/`)를 구현하고 `Finding` 을 반환한다.
2. 외부 도구는 미설치 시 건너뛰도록 한다.
3. `tests/` 에 테스트를 추가하고 `config.example.yml` 에 옵션을 문서화한다.
4. 서드파티 패키지는 `entry_points["procodewave.analyzers"]` 로 등록할 수 있다.
