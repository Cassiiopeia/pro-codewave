# ProCodeWave

git diff를 정적 분석해 **사이드이펙트·기능 결함·보안 위험**을 커밋/PR 전에 Markdown 리포트로 알려주는 CLI + GitHub Action 입니다.

## 무엇을 하나

- 변경된 diff에서 위험 패턴(SQL 인젝션 `${}`, XSS, null/예외 가드 누락 등)을 찾습니다.
- 변경된 메서드/SQL의 **호출자·형제 핸들러 비대칭**(한쪽에만 반영된 변경)과 상수 참조처를 `git grep` 및 선택적 Joern 콜그래프로 찾습니다.
- SQL ↔ Java ↔ Controller ↔ JSP/JS 영향 경로 리포트를 만듭니다.

> **솔직한 범위**: 휴리스틱은 **Java / Spring / MyBatis / JSP** 코드베이스에서 가장 강합니다. 그 외 언어는 diff 기반 일반 검사와 형제·영향 검색 수준만 동작합니다.

## 설치 (Windows / macOS / Linux)

요구사항: Python >= 3.9, git. (Joern 사용 시 JDK 21 — 설치 스크립트가 내려받음)

```sh
# macOS / Linux
sh setup.sh                 # 옵션: --skip-joern --install-hooks --install-repo-hooks <repo> --offline --home <dir>
```
```powershell
# Windows (PowerShell)
.\setup.ps1                 # 옵션: -SkipJoern -InstallHooks -InstallRepoHooks <repo> -Offline -HomeDir <dir>
```

기본은 온라인 `pip install`이며, `--offline`/`-Offline`은 `wheels/` 폴더를 사용합니다. 설치 후 `~/.pro-codewave/bin`(Windows: `%USERPROFILE%\.pro-codewave\bin`)을 PATH에 추가하세요. 설치 없이 `python -m procodewave ...`로도 실행됩니다.

## CLI 사용

```sh
pro-codewave init                                   # SQL/엔드포인트/Joern 인덱스 생성 (선택, 정확도 향상)
pro-codewave check --pre-commit                     # staged + unstaged + untracked
pro-codewave check --staged                         # staged만
pro-codewave check --commit <sha>                   # 특정 커밋
pro-codewave check --base origin/main --head HEAD   # PR/브랜치 범위
pro-codewave check --json                           # JSON 출력
pro-codewave doctor                                 # 환경 점검
pro-codewave cache-dir                              # 캐시 경로 출력
```

## 로컬에서 PR 올리기 전 실행

```sh
pro-codewave review                          # 현재 브랜치 vs 기본 브랜치(merge-base)
pro-codewave review --staged                 # 커밋 전
pro-codewave review --llm --fail-on high     # LLM 리뷰 포함, high 이상이면 exit 1
pro-codewave review --format sarif --output procodewave.sarif   # md | json | sarif
pro-codewave hook install [--fail-on high]   # pre-push 훅 (기본값 none: 차단 없이 결과만 출력)
pro-codewave hook uninstall                  # 훅 제거, 백업해 둔 기존 훅 복원
```

기존 `pre-push` 훅이 있으면 `pre-push.procodewave-bak`으로 백업하고 먼저 실행(체인)합니다. 한 번만 건너뛰려면 `git push --no-verify`.

## 프로파일 (.pro-codewave.yml)

저장소 루트의 `.pro-codewave.yml`(또는 `.pro-codewave.json`)이 어떤 분석기를 돌릴지, 제외 경로, LLM, `fail_on`을 정합니다. 파일이 없으면 변경 파일의 언어로 자동 감지합니다. YAML은 `pyyaml`이 있을 때만 읽고, 없으면 JSON을 사용하세요. 모든 키의 설명은 [config.example.yml](config.example.yml) 참고.

```sh
pro-codewave profile detect                  # 감지된 프로파일과 분석기 출력
pro-codewave profile init [--profile python] [--force]   # 시작용 .pro-codewave.yml 생성
pro-codewave profile init --from-example     # 주석 달린 config.example.yml 복사
pro-codewave config show                     # 합쳐진 최종 설정 확인
```

설정은 3계층입니다: 기본값 → 사용자(`~/.pro-codewave/config.json`) → 프로젝트(`.pro-codewave.yml`). 뒤가 앞을 덮습니다.

### LLM 엔진

```sh
pro-codewave review --llm                              # API 키 사용 (api)
pro-codewave review --llm --llm-engine claude-cli      # 로그인된 Claude Code, Read/Grep/Glob 만 허용
pro-codewave review --llm --llm-engine codex-cli       # 로그인된 Codex, read-only sandbox (명령 실행은 가능)
```

## npx 사용

Node 18+ 와 Python 3.8+ 가 있으면 설치 없이 실행됩니다.

```sh
npx github:Cassiiopeia/pro-codewave review --base origin/main
```

## 내부망 / 외부망

- 외부 도구 어댑터(semgrep, ruff, bandit, eslint 등)는 **PATH에 설치된 것만** 실행하고, 없으면 안내 메시지와 함께 건너뜁니다. 오류로 중단되지 않습니다.
- 외부망: `pip install semgrep ruff bandit`, `npm i -g eslint` 등으로 바로 설치할 수 있습니다.
- 내부망: pip/npm 미러로 같은 도구를 설치하거나, 설치 없이 내장 분석기(`java-web`, `generic`)만으로 사용하세요. `npx github:...` 는 GitHub 접근이 필요하므로 내부망에서는 저장소를 clone 해 `python -m procodewave review`를 쓰세요.

## pre-commit 훅

```sh
sh setup.sh --install-hooks                 # 전역 core.hooksPath 설정
sh setup.sh --install-repo-hooks /path/repo # 특정 저장소에만 설치
```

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
| `install-joern` | Joern 설치 여부 (느리지만 콜그래프 정확도 향상) |

정확한 기본값은 `action.yml`을 확인하세요. Joern은 선택 사항이며 없으면 `git grep` 폴백으로 동작합니다.

## 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `PROCODEWAVE_HOME` | `~/.pro-codewave` | venv/tools/cache 위치 |
| `PROCODEWAVE_JAVA_HOME` | 자동 탐색 | Joern용 JDK 경로 |
| `PROCODEWAVE_JOERN_BIN` | 자동 탐색 | joern 실행 파일 경로 |

## pi 확장

`pi` 에이전트 패키지로도 사용할 수 있습니다 (`package.json`의 `pi` 필드: `extensions/`, `skills/pro-codewave`).

## 테스트 / 라이선스

```sh
python -m unittest discover -s tests
```

MIT License — [LICENSE](LICENSE)

## LLM 리뷰 / 메인 머지 시 코드 리뷰 이슈

`main` 에 머지(push)되면 해당 커밋(첫 부모 대비)을 정적 분석 + LLM 으로 리뷰해, 코드 리뷰 GitHub Issue 를 만듭니다.

- 제목: `[저장소][커밋11자리] 커밋 제목 (결함 N건)` (없으면 `(특이 결함 없음)`), 라벨 `code-review`(+`defects`), 커밋 작성자를 assignee 로 지정
- 브랜치명/커밋 제목의 `#123` 은 "연결된 원본 일감"으로 표기, 같은 커밋의 이슈가 이미 있으면 건너뜀
- 필수 secret: `PROCODEWAVE_LLM_API_KEY` (워크플로의 `llm-api-key` 입력으로 전달)
- provider: `llm-provider` = `anthropic`(기본) | `openai` | OpenAI 호환(`llm-base-url` 지정), `llm-model` 로 모델 지정
- API 키가 없으면 LLM 없이 정적 분석 결과만 보고합니다. PR 코멘트도 키가 있으면 LLM 리뷰를 포함합니다.

---

# English (short)

**ProCodeWave** statically analyzes a git diff and prints a Markdown report on side effects, defects and security risks: risky patterns (SQL injection via `${}`, XSS, missing null guards), sibling-call asymmetry (a change applied to one handler but not its siblings), and SQL ↔ Java ↔ Controller ↔ JSP impact paths. Heuristics are strongest for **Java/Spring/MyBatis/JSP**; other languages only get generic diff checks and sibling/impact search.

- **Install**: Python >= 3.9; `sh setup.sh` (macOS/Linux) or `.\setup.ps1` (Windows). Online pip by default, `--offline` uses `wheels/`. Joern/JDK 21 optional (`--skip-joern`).
- **CLI**: `pro-codewave check --pre-commit`, `pro-codewave check --base origin/main --head HEAD`, `init`, `doctor`, `cache-dir`.
- **GitHub Action**: `uses: Cassiiopeia/pro-codewave@v1` with `fetch-depth: 0`; PR comment on `pull_request`, auto-created review Issue on release/deployment. See the YAML and inputs table above.
- **Env**: `PROCODEWAVE_HOME`, `PROCODEWAVE_JAVA_HOME`, `PROCODEWAVE_JOERN_BIN`.
- **Tests**: `python -m unittest discover -s tests`. **License**: MIT.
