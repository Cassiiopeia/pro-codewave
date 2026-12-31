<div align="center">

<img src="https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/hero.ko.png" alt="ProCodeWave: 고친 한 줄이 어디까지 번지는지 커밋 전에 알려 줍니다" width="100%">

**git diff 를 읽어 위험 패턴, 빠뜨린 형제 코드, SQL → Java → 화면 영향 경로를 커밋하기 전에 찾습니다.**

CLI · GitHub Action · 에이전트 스킬. 서버도 API 키도 필요 없습니다 (LLM 리뷰는 선택). Java / Spring / MyBatis / JSP 를 가장 깊게 봅니다.

**한국어** | [English](README.md) | [웹사이트](https://cassiiopeia.github.io/pro-codewave/ko.html)

[![CI](https://github.com/Cassiiopeia/pro-codewave/actions/workflows/ci.yml/badge.svg)](https://github.com/Cassiiopeia/pro-codewave/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/Cassiiopeia/pro-codewave?label=release)](https://github.com/Cassiiopeia/pro-codewave/releases) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) [![Docs](https://img.shields.io/badge/docs-site-4f46e5)](https://cassiiopeia.github.io/pro-codewave/)

</div>

## 30초 시작

```sh
npx github:Cassiiopeia/pro-codewave review --working
```

검사할 git 저장소에서 실행합니다. 먼저 설치할 것은 없습니다 (Node.js 18+, Python 3.9+).

| 하고 싶은 일 | 명령 |
|---|---|
| 커밋 전 내 변경 검사 | `pro-codewave review --working` |
| PR 올리기 전 브랜치 검사 | `pro-codewave review` |
| 호출 그래프까지 자세히 (Java 웹, Joern) | `pro-codewave init` 후 `pro-codewave check` |
| push 할 때 자동 검사 | `pro-codewave hook install --fail-on high` |
| LLM 에게도 검토 맡기기 | `pro-codewave review --llm --llm-engine claude-cli` |
| 에이전트에게 시키기 | `npx skills add Cassiiopeia/pro-codewave` 후 "커밋 전 검사해줘" |
| 팀 PR 에 자동 코멘트 | [GitHub Action](#github-action) |

![터미널: review 명령이 MyBatis 매퍼의 SQL 주입 위험을 알려 줌](https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/demo.ko.gif)

`review` 의 출력 형식은 `--format auto|text|md|json|sarif` 로 고릅니다 (기본값 `auto`).

| `--format` | 출력 |
|---|---|
| `auto` | 터미널에서 실행하면 색이 들어간 텍스트 화면. 파이프·리다이렉트로 넘기거나 `--output` 으로 파일에 쓰거나 `--llm` 을 켜면 Markdown |
| `text` | 파이프나 파일로 내보낼 때도 텍스트 화면. 표준 출력이 터미널이면 색이 들어가며, 터미널에서 `--output` 으로 파일에 쓸 때도 마찬가지 |
| `md` | Markdown 리포트 |
| `json` / `sarif` | 스크립트·코드 스캐닝용 JSON 또는 SARIF (색 없음) |

색을 끄려면 `NO_COLOR` 환경 변수를 아무 값으로나 설정하세요. 예: `NO_COLOR=1 pro-codewave review --working`

## 주요 기능

| 기능 | 하는 일 |
|---|---|
| 위험 패턴 | SQL 주입, XSS, 비밀키 노출, 셸 실행, TLS 검증 해제, null 가드 누락 |
| 형제 검사 | 형제 핸들러·파일에 함께 들어갔어야 할 변경이 빠졌는지 확인 (낮음으로 표시) |
| 영향 경로 | 바뀐 SQL·메서드를 DAO, Controller, 화면까지 추적 |
| 버전 규칙 (Python) | 규칙 6개: 저장소가 쓰는 라이브러리·서버 버전에서 깨지는 호출을 공식 문서 주소와 함께 지적. 함수 인자로 받은 객체는 따라가지 않음 |
| 외부 분석기 | ruff · bandit · eslint · gosec · clippy · semgrep, 직접 지정한 명령을 설치돼 있으면 실행 |
| 출력 | 터미널, Markdown, JSON, SARIF, PR 코멘트, 인라인 리뷰, Issue |
| 명령으로 설정 | `pro-codewave config set <키> <값>`, 파일 편집 불필요 |

![바꾼 SQL 한 줄이 DAO 와 Controller 를 거쳐 화면까지 추적됨](https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/impact.ko.png)

## 언어 지원

| 대상 | 수준 |
|---|---|
| Java · Spring · MyBatis · JSP | SQL 주입, XSS, null 가드, 형제 파일 호출 비대칭, SQL ↔ DAO ↔ Controller ↔ 화면 추적 |
| Python · JS/TS · Go · Rust | 비밀키 노출, 위험 API, TLS 검증 해제 + 설치된 린터 |
| JavaScript · TypeScript | async 함수를 조건으로 씀, 다른 파일 함수를 부르며 감싼 `catch` 가 오류를 받지 못함 (`await` 를 빠뜨린 두 가지뿐). 과거 커밋이 `await` 를 덧붙인 69곳 중에서는 0곳을 찾았음. Node.js 필요, 없으면 이 검사만 건너뜀. 첫 실행 때 npm 저장소에서 TypeScript 5.9.3 (약 20MB)을 받음. 실제 레포 18곳에서 3건(모두 진짜)이라 정밀도는 아직 못 잼. 요청 값이 HTML 로 써지는 규칙은 기본 꺼짐 |
| Kotlin (Android) | 외부 입력을 위험한 호출로 넘기는 exported 컴포넌트, 안전하지 않은 WebView 설정, 화면 누수, 메인 스레드의 `runBlocking`, 아무도 취소하지 않는 코루틴. `AndroidManifest.xml` 이 있어야 하며 누락률은 미측정 |
| C# | 해제하지 않는 프레임워크 객체, async 코드가 그냥 지나가는 `async void`, 바뀐 함수의 호출자·ASP.NET 경로·Unity 메시지. 소스만 읽음(복원·빌드 없음). .NET SDK 8 이상 필요: `python -m procodewave.engines.dotnet_sdk` |
| C/C++ | 함수 안의 누수·이중 해제·해제 뒤 사용·버퍼 넘침·형식 인자 개수(`cppcheck` 필요). 파일을 잇는 규칙 2종은 [기본 꺼짐](#cc-파일-간-규칙) |
| Dart · PHP · Ruby · Swift · Shell · 그 외 | 비밀키 노출, 공통 위험 패턴 (전용 분석은 없음) |

여러 언어가 섞인 변경은 언어별 분석기를 모두 돌립니다. Java 웹 분석은 Java 파일, MyBatis/iBatis 매퍼 XML, 또는 `pom.xml`·Gradle 빌드 파일이 있는 저장소에서 선택됩니다.

## 맞지 않는 경우

- 휴리스틱 검사라 오탐과 누락이 있습니다. 사람의 리뷰를 대신하지 않습니다.
- SQL 에서 화면까지의 영향 경로는 Java 웹 프로젝트만 됩니다.
- Python 2 코드는 문법 오류로 나옵니다.

### 규칙은 로직 버그를 찾지 못합니다

규칙은 알려진 패턴을 맞춰 보는 것이라, 코드가 하려던 일을 따라가지 못합니다. 실제 Python 버그 수정 16건([`bench/`](bench/README.md) 의 뒤 절반, 규칙을 고를 때 쓰지 않음)에서 규칙은 하나도 찾지 못했습니다. 1.8.0 에서 이 절반의 판정 대상 지적은 243건에서 2건, 테스트 파일 지적은 2152건에서 43건으로 줄었습니다. 소음이 준 것이지 버그를 더 찾게 된 것은 아닙니다. 남은 판정 대상 2건은 둘 다 틀린 지적입니다. 앞 절반은 조정에 썼습니다.

변경을 로직 오류까지 읽게 하려면 [AI 리뷰](#llm-리뷰)를 켜세요: `pro-codewave review --llm`. 실제 버그를 들여온 변경 25건(Python·Java·JavaScript/TypeScript 와 비공개 Flutter 코드, 방식을 고정한 뒤 한 번 실행)에서 15건을 찾았고, [코드를 직접 읽기](#코드를-직접-읽기-claude-cli-기본은-꺼짐)를 켜면 19.5건을 찾았습니다. 여전히 놓치는 버그가 있습니다.

### 정확도

공개 프로젝트 4개의 **전체 코드**를 검사해 지적을 코드와 대조했습니다 (2026-12, 표본 판정, 누락률은 미측정).

| 프로젝트 | 지적 수 (개선 전 → 후) | 남은 지적의 판정 |
|:--|--:|:--|
| flask | 9 → 3 | 설정 파일 실행 2건(의도된 기능), 테스트 키 1건(낮음) |
| express | 2 → 2 | 테스트의 XSS 예시 문자열(낮음) |
| gin | 5 → 5 | 테스트 인증서 1건, 테스트 코드 4건(낮음) |
| macrozheng/mall | 794 → 88 | `order by ${…}` 84건: 확인 대상 형태지만 이 저장소는 값이 모두 상수. 호출 누락 4건: 3건 오탐, 1건은 확인할 만함 |

**형제 호출 누락 검사는 오탐이 많아 "낮음"으로 표시합니다.** 평소에는 바꾼 줄만 검사하므로 지적은 훨씬 적습니다. 의도된 줄은 `pro-codewave:ignore` 주석으로 제외합니다.

### 속도

합성 Java/MyBatis 프로젝트 실측 (Apple Silicon Mac, Joern 미사용):

| 파일 수 | 첫 인덱싱 | 다시 인덱싱 | 리뷰 | 최대 메모리 |
|--:|--:|--:|--:|--:|
| 1,000 | 0.3 초 | 0.1 초 | 1.0 초 | 31 MB |
| 10,000 | 1.8 초 | 0.6 초 | 2.9 초 | 44 MB |

공개 프로젝트 [macrozheng/mall](https://github.com/macrozheng/mall) (Java 524개, 매퍼 76개): 인덱싱 1.7초(38 MB), 최근 1커밋 리뷰 0.4초, 파일 386개를 바꾼 10커밋 리뷰 약 20초(43 MB).

## 설치

`npx` 는 설치가 필요 없습니다. npm 으로 설치 (`npx pro-codewave review --working` 도 됩니다):

```sh
npm install -g pro-codewave
pro-codewave --version
```

저장소를 받아 설치하면 선택 사항인 Joern 호출 그래프도 준비합니다:

```sh
git clone https://github.com/Cassiiopeia/pro-codewave.git && cd pro-codewave
sh setup.sh --skip-joern          # Windows: .\setup.ps1 -SkipJoern
export PATH="$HOME/.pro-codewave/bin:$PATH"
pro-codewave doctor
```

옵션: `--install-hooks` · `--install-repo-hooks <repo>` · `--offline`(동봉한 `wheels/` 만 사용) · `--home <dir>`. Joern 은 선택이며 `--skip-joern` 을 빼면 JDK 21 과 함께 내려받습니다.

에이전트 스킬로 쓰기 (Claude Code, Codex, Cursor 등):

```sh
npx skills add Cassiiopeia/pro-codewave   # 설치 후 "커밋 전 검사해줘"
```

## 설정

기본값 → `~/.pro-codewave/config.json` → 저장소의 `.pro-codewave.yml` 순서로 덮어씁니다. 명령으로 바꿉니다:

```sh
pro-codewave config keys                    # 키·선택지·기본값 목록
pro-codewave config set fail_on high        # 이 저장소: high 이상이면 exit 1
pro-codewave config set llm.engine claude-cli --global   # 이 PC 의 모든 저장소
pro-codewave config get fail_on             # 적용되는 값
pro-codewave config unset fail_on           # 기본값으로
```

![config set 으로 fail_on 과 exclude 를 설정하는 터미널 화면](https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/config.ko.png)

YAML 파일의 주석은 보존합니다. `pyyaml` 이 없으면 새 파일은 `.pro-codewave.json` 으로 만듭니다. 옵션 설명은 [config.example.yml](config.example.yml), 합쳐진 결과는 `config show`.

### 언어

기본은 영어이며 한국어를 내장합니다.

| 방법 | 적용 범위 |
|---|---|
| `--lang ko` | 명령 한 번 |
| `PROCODEWAVE_LANG=ko` | 셸 또는 CI 작업 |
| `pro-codewave config set lang ko --global` | 내 모든 저장소 |
| `pro-codewave config set lang ko` | 이 저장소를 검사하는 모두 |
| Action 입력 `lang: ko` | 워크플로 하나 |

`--lang`, `PROCODEWAVE_LANG`, 저장소 설정, 사용자 설정 순으로 먼저 지정한 값이 적용됩니다. 언어 추가는 `procodewave/locales/` 에 파일 하나를 넣으면 됩니다.

### C/C++ 파일 간 규칙

다른 파일까지 포인터를 따라가는 규칙 2종입니다(Joern 필요): 다른 함수가 해제한 포인터를 다시 씀, 다른 함수가 돌려준 메모리를 해제하지 않음. **기본은 꺼져 있습니다.** 공개 저장소 6곳에서 지적이 0건이었고 지금까지 일부러 심은 오류만 잡았는데, 켜면 매번 저장소 전체를 분석하기 때문입니다. 켜려면 `~/.pro-codewave/config.json` 에:

```json
{"analyzers": [{"name": "c-cpp", "cross_file": true}, "generic"]}
```

### Python 규칙

기본으로 `ruff` 와 `bandit` 은 실제 고장이나 구체적 위험을 말하는 고정 목록만 실행합니다(정의되지 않은 이름, 깨진 포맷 문자열, `shell=True`, 안전하지 않은 YAML 로드). 프로젝트의 `ruff` 설정 중에서는 `builtins` 만 읽고(Python 3.11 이상, `_` 는 항상 인정), 문체 규칙은 꺼져 있으며, `bandit` 은 테스트 파일을 건너뜁니다. 설치된 버전이 모르는 규칙은 빼고 돌리며 보고서에 알려 줍니다. 목록과 규칙별 이유는 [`presets.py`](procodewave/analyzers/presets.py) 에 있습니다.

문체 규칙과 `bandit` 전체 규칙을 다시 켜려면 `~/.pro-codewave/config.json` 에 명령을 지정하세요. 이때 `ruff` 는 프로젝트 설정을 따릅니다.

```json
{"analyzers": [
  {"name": "ruff", "cmd": ["ruff", "check", "--no-cache", "--output-format", "sarif"]},
  {"name": "bandit", "cmd": ["bandit", "-q", "-f", "sarif"]},
  "generic"
]}
```

이 목록은 기본 분석기를 대체하므로 쓰고 싶은 분석기를 모두 적어야 합니다. 저장소의 `.pro-codewave.yml` 에 같은 항목을 쓰면 `--trust-repo-config` 가 있을 때 적용됩니다.

### 신뢰할 수 없는 저장소

검사 대상 저장소는 무엇을 실행할지, 코드가 어디로 갈지 정할 수 없습니다. 저장소 `.pro-codewave.yml` 의 분석기 `cmd` 와 `exts`, `severity`, `category`, `timeout`, `append_files`, 로컬 `config` 이외의 분석기 옵션, 그리고 `model`, `max_diff_chars`, `provider: none` 이외의 모든 `llm` 키는 **경고와 함께 무시**합니다. 사용자 설정(`config set … --global`)에 두거나, 믿을 수 있는 저장소에서만 `--trust-repo-config`(Action 입력 `trust-repo-config`)를 쓰세요. 포크 PR 을 검사하는 곳에서는 켜지 마세요.

ESLint 와 Cargo Clippy 는 분석 대상 프로젝트의 코드(`eslint.config.js`, `build.rs`)를 실행하므로, `--trust-repo-config` 를 붙이거나 사용자 설정에 `cmd` 를 직접 두지 않으면 **건너뜁니다**. 플래그가 없으면 저장소 밖을 가리키는 링크 파일은 읽지 않고, 저장소 `node_modules/.bin` 의 도구도 실행하지 않습니다.

### LLM 리뷰

| 엔진 | 인증 | 권한 |
|---|---|---|
| `api` (기본) | `ANTHROPIC_API_KEY` · `OPENAI_API_KEY` · `PROCODEWAVE_LLM_API_KEY` | diff 만 전송 |
| `claude-cli` | 로그인된 Claude Code | diff 만 전송, 도구 없이 실행 |
| `codex-cli` | 로그인된 Codex (0.177.4 로 확인) | diff 만 전송, 파일·명령 도구 끔 |

`api` 엔진의 기본 모델은 `claude-sonnet-5-6`(provider `anthropic`, 기본값) 또는 `gpt-6.2-sol`(provider `openai`)이고, `pro-codewave config set llm.model <이름>` 이나 `--llm-model <이름>` 으로 바꿉니다. 로컬 모델을 포함한 OpenAI 호환 서버는 provider 를 `openai`, 주소를 `llm.base_url`(사용자 설정이나 `--llm-base-url`, 저장소 설정은 안 됨), 모델을 `llm.model` 에 넣습니다. 이때는 API 키가 없어도 됩니다.

`copilot-cli` 는 GitHub Copilot 로그인을 쓰며 API 키가 필요 없습니다: [GitHub Actions 에서 Copilot 사용](#github-actions-에서-copilot-사용).

아래의 직접 읽기를 켜지 않는 한, 어느 엔진도 저장소나 이 PC 의 파일을 열 수 없습니다. 비밀이 담기는 파일(`.env`, 키·인증 파일)은 전송에서 뺍니다.

### 코드를 직접 읽기 (기본은 꺼짐)

`claude-cli` 는 자기 읽기 도구로 파일을 엽니다. `api`·`codex-cli`·`copilot-cli` 는 도구 없이 보고 싶은 줄·글자·폴더를 글로 요청하고 procodewave 가 가린 파일에서 답합니다. `claude-cli` 가 파일을 열 수 없을 때도 이 방식을 씁니다. 아래 측정은 `claude-cli` 의 도구 방식만 해당합니다.

`pro-codewave config set llm.read_code true --global` 로 켭니다. GitHub Action 에서는 `read-code: 'true'` 입력을 씁니다. 저장소 설정으로는 켤 수 없습니다. 켜면 **모델로 가는 것**: diff, 정적 검사 보고서, 커밋 정보, 그리고 리뷰 대상 파일 중 읽은 부분(비밀 파일 제외, 비밀값 가림).

**읽는 것.** 검토하는 커밋(또는 인덱스·작업 트리)의 추적 중인 글 파일을, 비밀 파일·링크를 빼고 비밀값을 가려 임시로 복사한 것입니다. 그 폴더 안의 `Read`·`Grep`·`Glob` 만 쓰고, 복사본은 끝나면 지웁니다.

**측정.** 만드는 데 쓰지 않은 변경 36건(실제 버그를 들여온 25건, 알려진 버그가 없는 11건). 값은 두 번 실행의 평균이고, 판정자 2명은 리뷰하는 모델과 같은 계열입니다.

| | diff 만 | 직접 읽기 |
|---|---|---|
| 찾은 버그 (25건 중) | 15.0 | 19.5 |
| 두 판정자가 모두 틀렸다고 한 지적 (버그 있는 변경) | 4 | 1 |
| 알려진 버그가 없는 11건의 지적 수 | 5.5 | 9.5 |
| 그중 틀린 지적 | 2 | 1 |

**한계.**

- 여전히 놓칩니다: 여기서 25건 중 평균 5.5건. 사람의 리뷰를 대신하지 않습니다.
- 버그가 없는 변경에서도 지적이 늘 수 있습니다.
- JavaScript/TypeScript 에서는 차이가 없었습니다.
- **diff 보다 훨씬 많은 코드가 모델로 전송됩니다.**
- 입력 토큰은 약 30배(대부분 캐시), 시간은 변경 하나에 약 100초(최대 약 4분)입니다.
- 폴더 경계는 운영체제 샌드박스가 아니라 Claude Code 의 권한 검사에 의존합니다. macOS 와 Windows 의 실제 Claude Code 로 확인했습니다.
- `claude-cli` 가 파일을 열 수 없으면(사용자 Claude 설정이 필요한 로그인, 오래된 판) 글로 요청하는 방식으로 읽고, 그것도 안 되면 diff 만으로 리뷰한 뒤 마지막 줄에 이유를 적습니다.

## GitHub Action

### GitHub Actions 에서 Copilot 사용

API 키 없이 워크플로 자체 토큰으로 PR 을 AI 리뷰합니다. 켜야만 동작합니다:

```yaml
permissions:
  contents: read
  pull-requests: write
  copilot-requests: write
steps:
  - uses: actions/checkout@v7
    with: {fetch-depth: 0}
  - uses: Cassiiopeia/pro-codewave@v1
    with:
      llm-engine: copilot-cli
```

- **GitHub Copilot 에 보내는 것**: 리뷰 지시문, 커밋 정보, 정적 검사 보고서, diff, `read-code` 를 켜면 요청한 파일 부분. 비밀값은 가리고 비밀이 담기는 파일은 뺍니다. CLI 는 빈 폴더에서 도구·MCP 서버·지침 파일 없이 실행합니다.
- **학습 사용**: 개인 요금제에서는 [Copilot 설정](https://github.com/settings/copilot)에서 끄지 않으면 GitHub 가 이 내용을 모델 학습에 쓸 수 있습니다. Copilot 을 켠 첫 PR 에 한 번 알려 줍니다.
- **비용**: 리뷰마다 Copilot 한도를 씁니다(시험에서 CLI 는 리뷰 1건에 premium request 1건으로 셌고, GitHub 는 사용량을 AI credit 으로 계산합니다). `push` 이벤트에서도 같습니다. **개인 계정도** [초과 사용](https://docs.github.com/en/copilot/concepts/billing-and-usage/individuals/billing) 예산을 설정해 두었으면 **돈이 나갈 수 있습니다**. 한도에서 멈추려면 [예산 설정](https://docs.github.com/en/billing/how-tos/set-up-budgets)을 보세요.
- **조직**: 사용량이 조직에 청구되므로, `copilot-organization-billing: 'true'` 를 주지 않으면 Copilot 을 부르지 않습니다.
- **모델과 품질**: 모델은 Copilot 이 고르며(`llm-model` 은 무시) 시험에서는 작은 모델이 뽑혔습니다. 이 리뷰의 품질은 우리가 재지 않았습니다. Copilot Free 로 한 달에 몇 번 리뷰할 수 있는지는 GitHub 가 수치를 공개하지 않아 알 수 없습니다.
- **한도가 끝나면** 댓글에 규칙 결과와 그 사실을 적습니다. PR 은 실패하지 않고 다른 수단으로 넘어가지 않습니다.
- **fork 에서 온 PR** 은 규칙 결과만 받습니다. 그 토큰으로는 Copilot 을 쓸 수 없고 pro-codewave 도 호출하지 않습니다. `pull_request_target` 에서 fork 코드에 이 액션을 돌리지 마세요.


PR 코멘트:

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
      - uses: actions/checkout@v7
        with: { fetch-depth: 0 }
      - uses: Cassiiopeia/pro-codewave@v1
        with:
          mode: comment
```

배포·릴리스 때 코드 리뷰 Issue:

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
      - uses: actions/checkout@v7
        with: { fetch-depth: 0 }
      - uses: Cassiiopeia/pro-codewave@v1
        with:
          mode: issue
          label: procodewave
```

| input | 설명 |
|---|---|
| `github-token` | 코멘트·Issue 작성 토큰 (기본 `github.token`) |
| `mode` | `auto` · `comment` · `issue` |
| `issue-when` | `findings` · `always` |
| `label` | 생성 Issue 라벨 |
| `base` / `head` | 비교 범위 (미지정 시 이벤트에서 추론) |
| `fail-on` | 이 심각도 이상이면 job 실패 |
| `install-joern` | 콜그래프 정확도 향상, 느림. Joern(약 1.8GB)을 받아 캐시 |

전체 입력은 [action.yml](action.yml). Joern 이 없으면 `git grep` 폴백으로 동작합니다. LLM 리뷰는 secret 을 `llm-api-key` 로 전달하세요.

## 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `PROCODEWAVE_HOME` | `~/.pro-codewave` | venv/tools/cache 위치 |
| `PROCODEWAVE_JAVA_HOME` | 자동 탐색 | Joern용 JDK 경로 |
| `PROCODEWAVE_JOERN_BIN` | 자동 탐색 | joern 실행 파일 경로 |

## 기여 · 라이선스

[CONTRIBUTING.md](CONTRIBUTING.md) · [CHANGELOG.md](CHANGELOG.md) · [SECURITY.md](SECURITY.md) · [SUPPORT.md](SUPPORT.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [Issues](https://github.com/Cassiiopeia/pro-codewave/issues)

```sh
python -m unittest discover -s tests
```

<!-- version-section -->
## 최신 버전 : v1.11.0 (2026-12-31)

[버전 기록](CHANGELOG.md)

---

<div align="center">

**MIT License** · README 이미지는 실제 출력으로 [`assets/render.py`](assets/render.py) 가 만듭니다

</div>
