# Changelog

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/), 버전은 [SemVer](https://semver.org/lang/ko/)를 따른다.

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
