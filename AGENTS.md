# AGENTS.md

git diff 를 검사하는 Python(3.9+) CLI. 같은 엔진을 CLI, GitHub Action, pre-push 훅, 에이전트 스킬이 사용.

## 구조
| 경로 | 역할 |
|:--|:--|
| `procodewave/core/` | 리뷰 파이프라인, 프로파일, 리포트 화면, 언어 정의 조회 |
| `procodewave/languages/<id>/` | 언어별 정의, semgrep 규칙, 예시 |
| `procodewave/tools.py` | 분석 도구 설치 (고정 버전) |
| `procodewave/analyzers/` | 분석기 (generic, java_web, semgrep, command 프리셋) |
| `procodewave/github_*.py` | PR 코멘트, 리뷰 이슈, SARIF, Check Run |
| `skills/pro-codewave/` | 에이전트 스킬 |

## 확인
```sh
python -m unittest discover -s tests
python -m procodewave lang test
python -m procodewave review --working
```

## 규칙
- 언어 추가 방법은 `CONTRIBUTING.md`. 언어별 값은 `procodewave/languages/<id>/` 에만 둠
- Python 3.9 지원 유지, 외부 도구는 없으면 건너뜀
- 위험 패턴 예시가 있는 줄(규칙, 테스트)은 `pro-codewave:ignore` 표시
- 비밀값과 사내 정보 커밋 금지
