# 🌊 ProCodeWave

**고친 한 줄이 어디까지 번지는지, 커밋하기 전에 알려 줍니다.**

[![CI](https://github.com/Cassiiopeia/pro-codewave/actions/workflows/ci.yml/badge.svg)](https://github.com/Cassiiopeia/pro-codewave/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Cassiiopeia/pro-codewave)](https://github.com/Cassiiopeia/pro-codewave/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

git diff 를 읽어 **위험 패턴, 빠뜨린 형제 코드, SQL → Java → 화면 영향 경로**를 찾는 CLI · GitHub Action · 에이전트 스킬입니다.
서버도 API 키도 필요 없습니다. (LLM 리뷰는 선택)

## 30초 시작

설치 없이, 검사할 git 저장소에서 실행합니다. (Node 18+, Python 3.9+)

```sh
npx github:Cassiiopeia/pro-codewave review --working
```

```
ProCodeWave  🟠 병합 전 확인 필요: 2건
working tree · python · 파일 1개

  1. 높음  셸/OS 명령을 변수 또는 shell=True 로 실행 (명령 주입 위험)
       app/run.py:4  (generic.os-command)
       │ subprocess.run(cmd, shell=True)

  2. 높음  TLS 인증서 검증 비활성화
       app/run.py:5  (generic.tls-verify-disabled)
       │ return requests.get(url, verify=False)
```

## 언제 무엇을 쓰나

| 하고 싶은 일 | 명령 |
|---|---|
| 커밋 전 내 변경 검사 | `pro-codewave review --working` |
| PR 올리기 전 브랜치 검사 | `pro-codewave review` |
| 호출 그래프까지 자세히 (Java 웹, Joern) | `pro-codewave init` 후 `pro-codewave check` |
| push 할 때 자동 검사 | `pro-codewave hook install --fail-on high` |
| LLM 에게도 검토 맡기기 | `pro-codewave review --llm --llm-engine claude-cli` |
| 에이전트에게 시키기 | `npx skills add Cassiiopeia/pro-codewave` 후 "커밋 전 검사해줘" |
| 팀 PR 에 자동 코멘트 | 아래 [GitHub Action](#github-action) |

`init` 은 **내 PC 에만** 색인을 만듭니다(`~/.pro-codewave/cache`, 저장소에 쓰거나 밖으로 보내는 것 없음).
`review` 는 필요한 색인을 알아서 만들므로 `init` 은 Joern 호출 그래프를 쓸 때만 필요합니다.
색인 상태는 `pro-codewave doctor --repo-path .` 로 확인합니다.

## 잘하는 것과 못하는 것

| 대상 | 수준 |
|---|---|
| Java · Spring · MyBatis · JSP | SQL 주입, XSS, null 가드, 명령 실행·TLS 검증 해제(semgrep), SQL ↔ DAO ↔ Controller ↔ 화면 추적 |
| Python · JS/TS | 문법을 읽는 semgrep 규칙(eval · 셸 명령 · TLS 검증 해제), 비밀키 노출 + ruff · bandit · eslint (자동 설치) |
| Go · Rust | semgrep 규칙(TLS 검증 해제, Go 셸 명령), 비밀키 노출 + gosec (Go 필요, clippy 는 설정으로 켬) |
| Kotlin · PHP · Ruby | semgrep 규칙(TLS 검증 해제와 일부 명령 실행·eval), 비밀키 노출 |
| C# · Swift · Dart | semgrep 규칙(TLS 검증 해제, 낮음), 비밀키 노출 |
| 그 외 | 비밀키 노출, 공통 위험 패턴 |

여러 언어가 섞인 변경은 언어별 분석기를 모두 돌립니다.

휴리스틱 검사라서 오탐과 누락이 있습니다. 사람의 리뷰를 대신하지 않습니다.

### 분석 도구

처음 필요할 때 `~/.pro-codewave/tools/` 에 고정 버전을 설치합니다. 프로젝트와 전역 환경은 건드리지 않습니다.
저장소의 ruff · eslint 설정을 쓰려면 `use_local_tools: true` 를 설정하세요.

| 도구 | 조건 | 못 쓰면 |
|:--|:--|:--|
| semgrep | Python 3.10+ (Intel Mac, Windows arm64 제외) | 글자 패턴 검사 |
| ruff · bandit | Python 3.10+ | 건너뜀 |
| eslint (JS) | Node 20.19+ / 22.13+ / 24+ | 건너뜀 |
| gosec | Go | 건너뜀 |

```sh
pro-codewave tools install      # 미리 설치 (pre-push 훅은 설치하지 않음)
pro-codewave tools list
pro-codewave review --no-install
```

### 정확도

공개 프로젝트 11개의 **전체 코드**를 검사해 지적을 코드와 대조했습니다 (2026-12, 표본 판정, 누락률은 미측정).

| 프로젝트 | 지적 수 (개선 전 → 후) | 남은 지적의 판정 |
|:--|--:|:--|
| flask | 9 → 4 | 설정 파일 실행 2건(의도된 기능), 테스트 키 1건(낮음), SHA-1 사용 1건(낮음, 도구 추가분) |
| express | 2 → 0 | |
| gin | 5 → 5 | 테스트 인증서 1건, 테스트 코드 4건(낮음) |
| macrozheng/mall | 794 → 84 | `order by ${…}` 84건(낮음): 확인 대상 형태지만 이 저장소는 값이 모두 상수 |
| slimphp/slim | - → 0 | |
| sinatra | - → 3 | 라이브러리의 `VERIFY_NONE`(낮음), 테스트의 `eval`(낮음), 문서 주석의 예시 키 1건(오탐) |
| reqwest | - → 10 | 테스트의 인증서 검증 해제 9건(낮음), 소스 안의 테스트 개인키 1건 |
| timber | - → 0 | |
| RestSharp | - → 15 | 모두 테스트의 가짜 키(낮음) |
| Alamofire | - → 9 | 모두 테스트의 가짜 비밀번호(낮음) |
| dart-lang/http | - → 14 | 테스트 인증서의 개인키 3건, 테스트의 비밀번호·검증 해제 11건(낮음) |

건수는 2.0.0rc1 기준이며, 고정한 커밋([tests/corpus.json](tests/corpus.json))을 CI 가 매번 다시 검사합니다.

**형제 호출 누락 검사는 오탐이 많아 기본으로 꺼져 있습니다.** `analyzers` 의 `java-web` 항목에 `call_inconsistency: true` 를 주면 켜집니다.
평소에는 전체가 아니라 바꾼 줄만 검사하므로 한 번에 보는 지적은 훨씬 적습니다.
의도된 줄은 `pro-codewave:ignore` 주석으로 제외합니다.

### 속도

합성 Java/MyBatis 프로젝트 실측 (Apple Silicon Mac, Joern 미사용):

| 파일 수 | 첫 인덱싱 | 다시 인덱싱 | 리뷰 | 최대 메모리 |
|--:|--:|--:|--:|--:|
| 1,000 | 0.3초 | 0.1초 | 1.0초 | 31 MB |
| 10,000 | 1.8초 | 0.6초 | 2.9초 | 44 MB |

공개 프로젝트 [macrozheng/mall](https://github.com/macrozheng/mall) (Java 524개, 매퍼 76개): 인덱싱 1.7초(38 MB),
최근 1커밋 리뷰 0.4초, 파일 386개를 바꾼 10커밋 리뷰 약 20초(43 MB).

## 설치

```sh
git clone https://github.com/Cassiiopeia/pro-codewave.git && cd pro-codewave
sh setup.sh --skip-joern          # Windows: .\setup.ps1 -SkipJoern
export PATH="$HOME/.pro-codewave/bin:$PATH"
pro-codewave doctor
```

- 옵션: `--install-hooks` · `--install-repo-hooks <repo>` · `--home <dir>`
- Joern(선택, 콜그래프 정확도 향상)은 `--skip-joern` 을 빼면 JDK 21 과 함께 내려받습니다.

## 설정

기본값 → `~/.pro-codewave/config.json` → 저장소의 `.pro-codewave.yml` 순서로 덮어씁니다.

```sh
pro-codewave profile init --from-example   # 주석 달린 예시 생성
pro-codewave config show                   # 적용된 설정 확인
```

키 설명은 [config.example.yml](config.example.yml)에 있습니다. YAML 은 `pyyaml` 이 있을 때 읽고, 없으면 `.pro-codewave.json` 을 쓰세요.

### LLM 리뷰

| 엔진 | 인증 | 권한 |
|---|---|---|
| `api` (기본) | `ANTHROPIC_API_KEY` · `OPENAI_API_KEY` · `PROCODEWAVE_LLM_API_KEY` | diff 만 전송 |
| `claude-cli` | 로그인된 Claude Code | Read · Grep · Glob 만 허용 |
| `codex-cli` | 로그인된 Codex | read-only sandbox (명령 실행은 가능) |

## GitHub Action

PR 코멘트 (pull_request):

```yaml
name: pro-codewave
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: Cassiiopeia/pro-codewave@v1
        with:
          mode: comment
```

배포 시 코드리뷰 Issue 자동 생성 (release / deployment / push):

```yaml
name: pro-codewave-deploy
on:
  release: { types: [published] }
  deployment:
permissions:
  contents: read
  issues: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: Cassiiopeia/pro-codewave@v1
        with:
          mode: issue
          label: procodewave
```

| input | 설명 |
|---|---|
| `github-token` | 코멘트/Issue 작성용 토큰 (기본 `github.token`) |
| `mode` | 출력 방식 (PR 코멘트 / Issue 등; `action.yml` 참조) |
| `issue-when` | Issue 생성 조건 |
| `label` | 생성 Issue에 붙일 라벨 |
| `base` / `head` | 비교 범위 (미지정 시 이벤트에서 추론) |
| `fail-on-findings` | 경고 발견 시 job 실패 여부 |
| `python-version` | 사용할 Python 버전 |
| `install-tools` | 분석 도구 설치·캐시 (기본 `true`) |
| `install-joern` | Joern 설치 여부 (느리지만 콜그래프 정확도 향상) |

정확한 기본값은 `action.yml`을 확인하세요. Joern은 선택 사항이며 없으면 `git grep` 폴백으로 동작합니다.

기본 브랜치 push 때는 코드 리뷰 Issue 를 만듭니다. LLM 리뷰를 넣으려면 secret `PROCODEWAVE_LLM_API_KEY` 를 `llm-api-key` 입력으로 전달하세요.

## 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `PROCODEWAVE_HOME` | `~/.pro-codewave` | venv/tools/cache 위치 |
| `PROCODEWAVE_AUTO_INSTALL` | `review` 는 `1` | `0` 이면 분석 도구를 설치하지 않음 |
| `PROCODEWAVE_JAVA_HOME` | 자동 탐색 | Joern용 JDK 경로 |
| `PROCODEWAVE_JOERN_BIN` | 자동 탐색 | joern 실행 파일 경로 |

## 기여 · 라이선스

[CONTRIBUTING.md](CONTRIBUTING.md) · [CHANGELOG.md](CHANGELOG.md) · [MIT License](LICENSE)

```sh
python -m unittest discover -s tests
```

---

# English

**ProCodeWave** reads a git diff and reports risky patterns, missed sibling changes and SQL → Java → UI impact paths, before you commit.
No server or API key needed. Deepest on Java / Spring / MyBatis / JSP; other languages get generic checks plus any installed linters.

```sh
npx github:Cassiiopeia/pro-codewave review --working
```

The CLI output and reports are currently in Korean.
