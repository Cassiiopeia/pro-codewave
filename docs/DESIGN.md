# diffguard 설계: 프로젝트별 프로파일 + 교체형 분석기

## 원칙
리뷰 엔진은 하나. **언어/프로젝트별로 바뀌는 것(분석기)** 과 **실행 시점(트리거)**, **결과 전달처(싱크)** 를 끼워 넣는 구조다.

```
 트리거                     코어 파이프라인                                  싱크
 ┌────────────────┐   ┌──────────────────────────────────────────┐   ┌──────────────────┐
 │ 로컬 CLI         │   │ 1 범위 결정 (--base/--head, PR, push)      │   │ 터미널/파일(md)   │
 │  diffguard review│──▶│ 2 프로파일 로드 (.diffguard.yml + 자동감지) │──▶│ PR 코멘트/인라인    │
 │ git pre-push 훅  │   │ 3 분석기 실행 → Finding[]                  │   │ GitHub Issue      │
 │ GitHub Action    │   │ 4 (선택) LLM 심층 리뷰 (Finding+diff 입력)   │   │ SARIF(Code Scan.) │
 │ (PR/push/release)│   │ 5 중복·오탐 제거, 점수화                    │   │ Check Run/Summary │
 └────────────────┘   └──────────────────────────────────────────┘   └──────────────────┘
```

## 핵심 계약
- `Finding`: `rule_id, severity(critical|high|medium|low|info), category(defect|security|sideeffect), file, line, end_line, message, evidence(코드 조각), analyzer`
- `Analyzer`: `name`, `applies(profile, changed_files) -> bool`, `run(ctx) -> list[Finding]`, 선택적 `index(ctx)` (무거운 인덱싱, 캐시 사용)
- `Sink`: `emit(report)` (markdown / sarif / github-issue / github-pr-comment / github-review)
- 코어는 `Finding`만 안다. 언어별 지식은 분석기 안에 가둔다.

## 분석기 종류 (프로파일에서 골라 쓴다)
| 분석기 | 대상 | 비고 |
|---|---|---|
| `java-web` | Java/Spring/MyBatis/JSP/JS | 현재 `static_analyzer.py`·SQL/엔드포인트/Joern 인덱스를 이쪽으로 이동 |
| `generic` | 모든 언어 | 비밀키/토큰 노출, 위험 API, 대용량 변경, 형제 파일 비대칭(이름 패턴) |
| `semgrep` | 다국어 | 외부 도구 어댑터: 설치되어 있으면 실행, JSON/SARIF를 `Finding`으로 변환 |
| `ruff`, `bandit` | Python | 외부 어댑터 |
| `eslint` | JS/TS | 외부 어댑터 |
| `gosec`, `spotbugs` 등 | Go, Java | 어댑터는 `diffguard/analyzers/<name>.py` 한 파일로 추가 |
| `command` | 무엇이든 | 프로파일에 `cmd`와 출력 형식(sarif/json-lines)을 적으면 어댑터 없이 연결 |
| `llm` | 모든 언어 | 위 결과를 힌트로 받아 결함 설명·재현 절차를 작성 (`llm_review.py`) |

서드파티 분석기는 `entry_points["diffguard.analyzers"]` 로 등록할 수 있다 (패키지 설치만으로 인식).

## 프로파일: 저장소 루트 `.diffguard.yml`
```yaml
version: 1
profile: auto            # auto | java-web | python | node | go | generic | <사용자 정의>
base: origin/main        # 로컬 review 기본 비교 대상 (없으면 기본 브랜치 자동 감지)
analyzers:               # profile이 auto면 확장자로 추정, 직접 지정하면 그대로
  - java-web: {joern: false}
  - semgrep: {config: p/owasp-top-ten}
  - generic
exclude: ["**/vendor/**", "**/*.min.js"]
llm:
  provider: anthropic    # anthropic | openai(호환 엔드포인트) | none
  model: ""
  max_diff_chars: 120000
sinks:
  pull_request: [pr-comment, sarif]
  push_default_branch: [issue]
  local: [markdown]
fail_on: high            # none | low | medium | high | critical | findings
```
- 파일이 없으면 `auto`: 변경 파일 확장자 비율로 프로파일을 고른다 (`.java/.jsp/.xml` → java-web, `.py` → python …).
- 모노레포는 `paths:` 블록으로 디렉터리별 프로파일을 나눈다.

## 실행 방식
- **로컬(PR 올리기 전)**: `diffguard review [--base origin/main] [--llm] [--format md|sarif|json]` → 현재 브랜치와 기본 브랜치의 merge-base 범위를 리뷰. `--staged` 로 커밋 전 점검, `diffguard hook install` 로 pre-push 훅 설치(결과가 `fail_on` 이상이면 push 차단은 옵션).
- **GitHub Action**: 같은 코어를 호출. PR → 인라인 리뷰·코멘트, 기본 브랜치 push → 사내 Redmine 일감과 같은 형식의 이슈, SARIF 업로드(Code Scanning 가능 시).
- **재사용 워크플로**: `uses: Cassiiopeia/diffguard/.github/workflows/review.yml@v1` 한 줄로 팀 레포에 적용.

## 확장 순서 (현재 코드 기준)
1. `Finding`/`Analyzer`/`Sink` 인터페이스와 `.diffguard.yml` 로더 추가 (`diffguard/core/`).
2. 기존 `static_analyzer.py` 결과를 `java-web` 분석기가 `Finding`으로 변환하도록 감싼다 (내부 로직은 유지).
3. `generic`, `semgrep`, `command` 분석기 추가.
4. 싱크 분리: markdown, sarif, github(코멘트/인라인/이슈).
5. `diffguard review`, `hook install`, 프로파일 자동 감지.

## 결정 사항 / 한계
- 언어별 정밀 분석은 외부 도구(Semgrep 등)에 위임한다. 직접 만들 가치가 있는 것은 사내 도메인 규칙(형제 핸들러 누락 등)뿐이다.
- LLM 단계는 선택 사항이며 비용이 든다. 키가 없으면 정적 결과만 낸다.
- Code Scanning(SARIF 업로드)은 private 레포에서 GitHub Advanced Security가 있어야 한다. 없으면 코멘트/이슈 싱크만 쓴다.

## 설정 계층과 에이전트 보조 설정 (config.example)
설정은 3계층으로 합쳐진다. 뒤가 앞을 덮는다.

| 계층 | 위치 | 용도 | 커밋 |
|---|---|---|---|
| 기본값 | 패키지 내장 `defaults` | 안전한 기본 동작 | - |
| 사용자 | `~/.<tool>/config.json` | LLM 제공자/키 참조, 프로젝트별 로컬 경로, 도구 설치 위치 | 안 함 (비밀 포함 가능) |
| 프로젝트 | `<repo>/.<tool>.yml` | 분석기·제외 경로·fail_on·싱크 | 함 (팀 공유) |

- 레포에 `config.example.yml` (주석으로 모든 키의 의미·선택지·예시를 설명)을 둔다. 사람이 아니라 **에이전트에게 주는 힌트**이기도 하다.
- 에이전트 흐름(스킬 `SKILL.md`에 명시): ① `<tool> profile detect --json` 으로 언어·골격 확인 → ② `config.example.yml` 을 읽고 → ③ 레포를 훑어 알맞은 분석기·제외 경로·`fail_on` 을 채운 `.<tool>.yml` 초안 작성 → ④ 사용자 확인 후 저장. 비밀값(API 키)은 파일에 쓰지 않고 환경변수 이름만 적는다(`llm.api_key_env`).
- 여러 프로젝트를 로컬에서 돌릴 때는 사용자 설정의 `projects:` 에 `경로 → 프로파일` 매핑을 두어 한 번 설정으로 재사용한다.
- CLI: `profile init --from-example` (예시 기반 초안), `profile detect --json` (에이전트용 사실 출력), `config show` (병합 결과와 값의 출처 표시, 비밀값 마스킹).

## 배포 형태
- GitHub Action(`uses: <owner>/<repo>@v1`), npm(`npx <tool> review`), 에이전트 스킬(`npx skills add <owner>/<repo>` — `skills/<name>/SKILL.md` 규약), pi 확장.
