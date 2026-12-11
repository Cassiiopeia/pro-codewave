# diffguard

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

기본은 온라인 `pip install`이며, `--offline`/`-Offline`은 `wheels/` 폴더를 사용합니다. 설치 후 `~/.diffguard/bin`(Windows: `%USERPROFILE%\.diffguard\bin`)을 PATH에 추가하세요. 설치 없이 `python -m diffguard ...`로도 실행됩니다.

## CLI 사용

```sh
diffguard init                                   # SQL/엔드포인트/Joern 인덱스 생성 (선택, 정확도 향상)
diffguard check --pre-commit                     # staged + unstaged + untracked
diffguard check --staged                         # staged만
diffguard check --commit <sha>                   # 특정 커밋
diffguard check --base origin/main --head HEAD   # PR/브랜치 범위
diffguard check --json                           # JSON 출력
diffguard doctor                                 # 환경 점검
diffguard cache-dir                              # 캐시 경로 출력
```

## pre-commit 훅

```sh
sh setup.sh --install-hooks                 # 전역 core.hooksPath 설정
sh setup.sh --install-repo-hooks /path/repo # 특정 저장소에만 설치
```

## GitHub Action

PR 코멘트 (pull_request):

```yaml
name: diffguard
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
      - uses: Cassiiopeia/diffguard@v1
        with:
          mode: comment
```

배포 시 코드리뷰 Issue 자동 생성 (release / deployment / push):

```yaml
name: diffguard-deploy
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
      - uses: Cassiiopeia/diffguard@v1
        with:
          mode: issue
          label: diffguard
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
| `DIFFGUARD_HOME` | `~/.diffguard` | venv/tools/cache 위치 |
| `DIFFGUARD_JAVA_HOME` | 자동 탐색 | Joern용 JDK 경로 |
| `DIFFGUARD_JOERN_BIN` | 자동 탐색 | joern 실행 파일 경로 |

## pi 확장

`pi` 에이전트 패키지로도 사용할 수 있습니다 (`package.json`의 `pi` 필드: `extensions/`, `skills/diffguard`).

## 테스트 / 라이선스

```sh
python -m unittest discover -s tests
```

MIT License — [LICENSE](LICENSE)

---

# English (short)

**diffguard** statically analyzes a git diff and prints a Markdown report on side effects, defects and security risks: risky patterns (SQL injection via `${}`, XSS, missing null guards), sibling-call asymmetry (a change applied to one handler but not its siblings), and SQL ↔ Java ↔ Controller ↔ JSP impact paths. Heuristics are strongest for **Java/Spring/MyBatis/JSP**; other languages only get generic diff checks and sibling/impact search.

- **Install**: Python >= 3.9; `sh setup.sh` (macOS/Linux) or `.\setup.ps1` (Windows). Online pip by default, `--offline` uses `wheels/`. Joern/JDK 21 optional (`--skip-joern`).
- **CLI**: `diffguard check --pre-commit`, `diffguard check --base origin/main --head HEAD`, `init`, `doctor`, `cache-dir`.
- **GitHub Action**: `uses: Cassiiopeia/diffguard@v1` with `fetch-depth: 0`; PR comment on `pull_request`, auto-created review Issue on release/deployment. See the YAML and inputs table above.
- **Env**: `DIFFGUARD_HOME`, `DIFFGUARD_JAVA_HOME`, `DIFFGUARD_JOERN_BIN`.
- **Tests**: `python -m unittest discover -s tests`. **License**: MIT.
