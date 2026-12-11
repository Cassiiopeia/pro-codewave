# Changelog

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/), 버전은 [SemVer](https://semver.org/lang/ko/)를 따른다.

## [2.0.0rc1] - 2026-12-11
### 추가
- semgrep 규칙(Python, JS/TS): 문자열·주석·고정 인자는 지적하지 않음. 못 쓰는 환경은 기존 글자 패턴으로 검사
- 분석 도구(semgrep·ruff·bandit·eslint) 자동 설치: `~/.pro-codewave/tools/` 에 고정 버전. `tools list` · `tools install` · `review --no-install`
- `lang test`: 언어 폴더의 규칙을 예시로 검증
- semgrep 규칙: Java·Kotlin, Go, Rust, PHP, Ruby, C#, Swift, Dart
- gosec 자동 설치 (Go 가 있는 환경)
- `lang new <id>`: 언어 폴더 생성
- 고정한 공개 저장소의 규칙별 지적 수를 CI 에서 비교 (`tests/corpus.json`)
### 변경 (호환 주의)
- Java: 형제 호출 누락 검사는 기본 꺼짐, `order by ${…}` 는 "낮음"
- 내부망용 `--offline` / `-Offline` 옵션과 `wheels/` 제거
- gosec 은 주입·TLS·키 길이 규칙만, cgo 는 끄고 실행
- fork PR 에서는 `pro-codewave:ignore`·`nosec`·`noqa` 제외 표시를 인정하지 않음
- 언어 정의 위치: `procodewave/languages/<id>/`
- 도구 결과는 추가된 줄만 보고, bandit 은 중간 이상·신뢰도 높음만, ruff 는 저장소 설정 대신 E9·F 규칙만
- 자동 설치가 실패하면 1시간 동안 다시 시도하지 않음 (`tools install` 은 바로 시도)
- 저장소의 `node_modules/.bin` 도구와 eslint 설정은 `use_local_tools: true` 일 때만 사용
- clippy 는 기본 꺼짐 (`analyzers` 에 `cargo-clippy` 추가)
- fork PR 에서는 저장소의 `command` 분석기, 실행 설정(`cmd` 등), `use_local_tools`, clippy 를 무시
- Action `install-tools` 기본값 true
- 기존에 설치한 pre-push 훅은 `pro-codewave hook install` 을 다시 실행해야 자동 설치가 꺼짐
### 수정
- Java 검사가 큰 변경에서 느려지던 문제 (524개 파일 전체 검사 276초 → 40초)
- 체인·구조체처럼 여러 줄인 지적은 문제가 있는 줄을 가리킴, `Tests/`·`spec/`·`integration_test/` 도 테스트 코드로 판정
- 커밋이 1개인 저장소에서 기준 없이 검토하면 실패하던 문제

## [1.3.0] - 2026-12-11
### 수정
- 오탐: MyBatis Generator `${criterion.condition}`, 조회 조건 조립을 핵심 호출로 본 호출 누락, 문서의 설정 예시
### 변경
- 테스트 코드의 위험 API·하드코딩 지적은 "낮음", 형제 호출 누락은 "낮음"
- README 에 정확도 측정 결과 공개

## [1.2.2] - 2026-12-11
### 변경
- GitHub Actions 의존 버전 갱신. 자체 호스팅 러너는 2.327.1 이상 필요
- Marketplace 등록용 branding 추가

## [1.2.1] - 2026-12-11
### 수정
- `git add` 전의 새 파일 중 Java·JS·C 외(Python, TS, Go, `.env` 등)가 검사에서 빠지던 문제

## [1.2.0] - 2026-12-11
### 추가
- 여러 언어가 섞인 변경은 언어별 분석기를 모두 실행, Dart·PHP·Ruby·Swift 프로파일, Kotlin 인식
- 언어 정의 단일 원본 `procodewave/core/languages.json`
- PHP 명령 실행·`eval($…)`, Rust 인증서 검증 해제 규칙
### 변경
- 리포트: 같은 경고 묶기, 코드 줄 링크, 긴 경로 표 제거. 리뷰 이슈는 위험 내용을 먼저 표시
- `review` 가 Java SQL·엔드포인트 색인을 자동 생성 (`init` 은 Joern 호출 그래프에만 필요), `doctor` 에 색인 상태 표시

## [1.1.3] - 2026-12-11
### 수정
- MyBatis/iBatis 매퍼가 아닌 XML(logback 설정 등)의 `${...}` 를 SQL 주입으로 잡던 오탐
- Joern 이 없을 때 존재하지 않는 설치 스크립트를 안내하던 문구

## [1.1.2] - 2026-12-11
### 수정
- README 등 문서의 설명·예시 문장을 보안 지적으로 잡던 오탐 (문서는 비밀값 유출만 검사)

## [1.1.1] - 2026-12-11
### 수정
- PR 코멘트에서 안내·범위가 두 번 나오던 문제, 40자 SHA 표시, 지적이 없던 PR 에 "(해결됨)" 이 붙던 문제

## [1.1.0] - 2026-12-11
### 변경
- 리포트 화면 개편(판정, 심각도 표, 접히는 상세), 터미널용 색상 출력 `--format auto|text`, 리뷰 이슈에서 작성자 이메일 제거
- README 재작성

## [1.0.1] - 2026-12-11
### 수정
- macOS 에서 호출자·참조 추적이 항상 비던 문제 (git grep 정규식)

## [1.0.0] - 2026-12-11

### Added
- 교체형 분석기 구조: `java-web`, `generic`, `semgrep`, `command` 및 외부 어댑터(ruff, bandit, eslint 등).
- 프로젝트 프로파일 `.pro-codewave.yml` 과 3계층 설정(기본값 / `~/.pro-codewave/config.json` / 프로젝트), `config.example.yml`.
- `pro-codewave review`, `profile detect|init`, `config show`, `hook install` CLI.
- 싱크: markdown, sarif, GitHub PR 코멘트/인라인 리뷰, 이슈.
- 선택적 LLM 리뷰 단계(anthropic / openai 호환).
- GitHub Action, 재사용 워크플로, npm(`npx`), 에이전트 스킬(`npx skills add`), pi 확장.
- CI 및 릴리스 워크플로(태그 `v*` → Release + 플로팅 메이저 태그).
