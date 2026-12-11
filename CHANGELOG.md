# Changelog

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/), 버전은 [SemVer](https://semver.org/lang/ko/)를 따른다.

## [Unreleased]
### 추가
- `--llm-engine claude-cli | codex-cli`, `config show`, `profile init --from-example`, 사용자 설정 계층
- 파일 해시 증분 캐시(SQL 인덱스), `Finding.fingerprint`
### 변경
- java-web 분석기를 패키지와 규칙 파일(`rules.json`)로 분해, 특정 제품 전용 규칙 제거
### 수정
- 이름 변경 잔재, 없는 ref 처리, pre-push 훅 중복 실행, 내부망 오프라인 설치, 오탐, CI

## [Unreleased]

### Added
- 교체형 분석기 구조: `java-web`, `generic`, `semgrep`, `command` 및 외부 어댑터(ruff, bandit, eslint 등).
- 프로젝트 프로파일 `.pro-codewave.yml` 과 3계층 설정(기본값 / `~/.pro-codewave/config.json` / 프로젝트), `config.example.yml`.
- `pro-codewave review`, `profile detect|init`, `config show`, `hook install` CLI.
- 싱크: markdown, sarif, GitHub PR 코멘트/인라인 리뷰, 이슈.
- 선택적 LLM 리뷰 단계(anthropic / openai 호환).
- GitHub Action, 재사용 워크플로, npm(`npx`), 에이전트 스킬(`npx skills add`), pi 확장.
- CI 및 릴리스 워크플로(태그 `v*` → Release + 플로팅 메이저 태그).
