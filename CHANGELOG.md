# Changelog

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/), 버전은 [SemVer](https://semver.org/lang/ko/)를 따른다.

## [Unreleased]
### Fixed
- `api` engine: a server set with `llm.base_url` is used without an API key, and no empty `Authorization` header is sent. `llm-provider: openai-compatible` works as `openai`, as the Action input says (#198).
- A CLI engine that is sent a conversation separates the turns with a mark made for that conversation, so reviewed code cannot pretend to be an earlier reply (#198).

### Changed
- Without an API key the report now says how to set one up. Internal: every engine name and what each engine needs, costs and where it runs is in one table (#198).

## [1.11.0] - 2026-12-31
### Fixed
- AI review with an API key failed for everyone who had not set a model: the default `claude-sonnet-4-5` was retired on the Anthropic API on 2026-11-30, and the report kept the rule results only. The `api` engine's defaults are now `claude-sonnet-5-6` and `gpt-6.2-sol` (`gpt-4.1` shuts down on 2027-01-14) (#200).
- A model the provider no longer serves is named in the report, with the setting to change (`llm.model`). An answer cut at the output limit is said in the report.

### Changed
- Price of the default models per million input/output tokens, as documented on 2026-12-31: Anthropic $3/$15 before, $2/$10 now; OpenAI $2/$8 before, $2/$10 now. The new models think before answering and that is billed as output, so a review can use more output tokens; the output limit is 16000 (was 8000). Set another model with `llm.model`.

### Added
- `llm.read_code` (user settings only, off unless set; `claude-cli` only): claude may read the code itself before answering, so a large change is no longer limited to the diff that fits. It gets a temporary copy of the tracked text files of the reviewed commit, index or working tree, without secret files and links and with secret values masked, and only the `Read`, `Grep` and `Glob` tools inside that folder; no settings files are read. The copy is removed afterwards. If reading fails (old claude, a login that needs the user settings, time or usage limit) the review is made from the diff and says so. The folder boundary was checked with real Claude Code on macOS and Windows. A repository config cannot turn it on, also with `--trust-repo-config`. On 25 changes with a real bug, not used to build it: 15.0 found from the diff, 19.5 with reading (average of two runs); about 30 times the input tokens and about 100 seconds per change. It still misses bugs, and a change without a bug can get more findings (see the README). Other engines review from the diff as before; reading with every engine comes next. Much more of your code is sent to the model, and many more input tokens are used (#182).

## [1.10.1] - 2026-12-31
### Fixed
- CLI review engines no longer take the reviewer's own settings: `claude-cli` runs with effort `xhigh`, default model (claude-sonnet-5-6, when none is configured), report language and output style, with auto memory off; `codex-cli` runs with effort `xhigh` (`high` for a model that does not take it). `copilot-cli` still chooses the model itself and offers no effort setting here (#190). The report ends with the engine, model and effort used. If you relied on the default model of your own Claude settings (for example Opus), set it here: `pro-codewave config set llm.model <name>` or `--llm-model <name>`. With Bedrock, Vertex, Foundry or a custom base URL no model is forced. `xhigh` was the best on average in our measurement but writes about 3.4 times the output tokens of `medium`: lower it with `pro-codewave config set llm.effort medium --global`. A CLI engine call may now take up to 30 minutes (was 15).

## [1.10.0] - 2026-12-30
### Added
- `copilot-cli` LLM engine (#128): AI review with GitHub Copilot, in GitHub Actions with the workflow's own token (`llm-engine: copilot-cli`, `copilot-requests: write`). Off by default. No tools for the model; fork pull requests are skipped, organization repositories too unless `copilot-organization-billing: 'true'`; a spent allowance leaves the rules result with a note.
- Dart call graph from the Dart analysis server, without running `pub get` or any repository code. Downloading the locked package sources from pub.dev is opt-in (#133). Not used by a review yet.

### Changed
- JavaScript and TypeScript: an async function used as a condition is reported when it is defined in the same file too (#136).

### Fixed
- Windows: the JavaScript and TypeScript rules reported nothing, and Dart tracing found no calls, without saying so. Present in 1.9.1 (#174).
- Line numbers no longer shift after a form feed, U+2028 or a similar character in a file or diff: a finding could be dropped or commented on the wrong line. Lines end at `\n` only (#176).
- An analyzer that prints JSON lines no longer loses a record whose text holds U+2028 or U+2029.

## [1.9.1] - 2026-12-30
1.9.0 was tagged but never published (its release tests failed), so 1.9.1 is the first release with everything listed under 1.9.0.

### Added
- C/C++ analyzer (`c-cpp`, #135): `cppcheck` results for leaks, double free, use after free, out-of-bounds and format argument count, and two rules across functions and files (use after another function freed it, returned allocation never freed) that are off unless `cross_file` is set: they have no hit on a public project yet. Ignored failure returns and unbounded copies across functions are not checked.

### Fixed
- C#: with an SDK that ships the netstandard reference pack (the usual installers, GitHub runners) basic types did not resolve and the rules reported nothing without saying so. The pack is left out now, and references that still do not resolve are reported as C# not checked (#134).

## [1.9.0] - 2026-12-30 (not published)
Calls are now traced across files for C#, JavaScript/TypeScript and (engine only) C/C++. C# and JavaScript/TypeScript have their first rules; the C/C++ rules are listed under 1.9.1.

### Added
- JavaScript and TypeScript: call graph on the TypeScript language service with Express, Next.js and React entry points (#136). Needs Node.js; without it only this check is skipped. TypeScript is downloaded once, on the first run.
- JavaScript and TypeScript rules that need two files: an async function used as a condition, and a call whose error the surrounding `catch` cannot see. A third (request values written as HTML) is off by default (#136).
- C# analyzer (`csharp`, #134): calls traced by Roslyn from source only (no restore, build or MSBuild), entry points (ASP.NET controllers and minimal API, Unity messages), and two rules on by default: a framework disposable that is never disposed, and `async void` that async code moves past or a web request runs. `blocking-wait` and `sql-from-string` exist but are off (too few or wrong findings on real code); enable them with the analyzer option `rules`. Needs a .NET SDK 8 or later, installed only on request with `python -m procodewave.engines.dotnet_sdk`.

### Changed
- Call links across units (C#): a target is dropped only when no unit contains both the caller and the target, so an implementation wired by dependency injection is kept. Such calls through an interface are `one_of`, not `certain` (#130).
- Version rules follow an imported name to the repository file that creates it (engine, client, Pydantic model), and know Flask-SQLAlchemy `db.engine` (#140).

### Fixed
- Kotlin call graph: a method or property reference (`::name`) now links to the function it names instead of a generated wrapper, and the constructor of an anonymous object is no longer a target (#130).
- C and C++ call graph: a call no longer links to whichever same-named body came first. Platform builds are `one_of`; unqualified calls inside a namespace, `.c` bodies hidden by a header declaration and virtual overrides are no longer lost (#135).
- Java, Kotlin, JavaScript and C/C++ tracing skipped `test` and `tests` folders (Java `src/test/java` included); they are traced now (#135).

### Known limits
- C/C++: template-heavy code is still weak and test cases written with gtest-style macros are not traced; both are reported as not checked.
- C/C++: a function defined only under a platform `#if` is linked even where another platform uses a macro of the same name.

## [1.8.0] - 2026-12-30
Two different kinds of change. New rules that can find bugs the review missed before: version rules and Kotlin (Android). Fewer wrong findings in Python: the `ruff` and `bandit` change, which finds no additional bugs.

Rules alone do not find logic bugs. On the holdout half of the Python test set (16 real bug fixes, not used to choose the rules) they found 0 of 16, before and after this release. For bugs in program logic, turn on the AI review (`--llm`).

### Added
- Six version rules for Python (`version-rules`): Elasticsearch 8 wildcard delete, pandas 2.0 `append`, Pydantic 2 required `Optional`, SQLAlchemy 2.0 `engine.execute`, PyYAML 6 `yaml.load`, httpx 0.28 `app`/`proxies`. A call is reported only when the version in use is known from the repository, the change is stated on an official page and the call matches. Limit: an object is recognized only when the same file creates it, so one passed in or imported from another file is not reported (#140).
- Kotlin (Android) analyzer (`kotlin-android`, #132): exported components that pass outside input to a dangerous call, unsafe WebView settings, leaked screens, `runBlocking` on the main thread, coroutines that nothing cancels, and (with Joern) blocking work a screen reaches through other files. It runs only in repositories with an `AndroidManifest.xml`. Rules without a hand-checked real finding are reported as low. Limits: on seven public apps it reported 4 places in total (one checker, rules tuned on those apps), the miss rate is not measured, and the cross-file main-thread rule found nothing in a real app.

### Changed
- Python review reports far fewer style and test remarks (#151). `ruff` now runs a fixed list of failure rules, whatever the project's lint settings are, and `bandit` runs only rules that name a concrete risk and skips test files. On the holdout half, judged findings went from 243 to 2 and findings in test files from 2152 to 43. Both remaining judged findings are wrong: Python 2 code reported as a syntax error. The tuning half was used to choose the rules (wrong findings there: 277 to 1, 7 disputed). This lowers wrong findings; it does not find more bugs. To get style rules back, set the `ruff` and `bandit` commands in your user config (see README).
- Python findings from `ruff` are no longer all `low`: code that cannot compile is `high`, code that raises when the line runs is `medium` (test files stay `low`). With `fail_on: high` or `medium` such a finding now fails the run.
- Rules the installed `ruff` or `bandit` does not know are left out and listed in the report, and files a tool could not scan are named (#151).

### Known limits
- Python 2 code is reported as a syntax error.
- `bandit` 1.7.9 and 1.8.0 on Python 3.14 cannot scan files; the report says `could not scan`.

## [1.7.0] - 2026-12-30
### Fixed
- The shared call graph trace never ran on Windows: `joern.bat` split the script parameters at `=` (#139).

### Changed
- Call graph format 2: `one_of` between certain and uncertain, unit dependencies, C# line numbers counted from 1 (#130).
### Added
- Dart call graph from the Dart analysis server, without running `pub get` or any repository code. Downloading the locked package sources from pub.dev is opt-in (#133). Not used by a review yet.

- Joern is no longer tied to one version or file name: the installer reads the releases from GitHub, picks the archive for your OS and CPU by pattern, verifies the published checksums, and traces a small Java and Python sample. A release that fails steps back to earlier ones and then to the tested version. Only releases at least 3 days old are used, and a working install is kept (#139).

## [1.6.3] - 2026-12-30
### Security
- Secret values were not hidden in some tools' findings. Updating is recommended, and if a secret already appeared in a review comment or issue, replace it.
- Hardened how external analyzers are started inside the reviewed repository. Updating is recommended.
### Added
- Common call graph result format for tracing engines (`procodewave/core/callgraph.py`, `procodewave/core/CALL_FORMAT.md`, #130). Not used by a review yet.
- Joern export keyed by full names for Python, Java, Kotlin, C, JavaScript and C# (`procodewave.engines.joern`, #130). Not used by a review yet.

## [1.6.2] - 2026-12-30
### Fixed
- Installing Joern failed for every new user: `joern-cli.zip` is no longer published. `setup.sh`, `setup.ps1` and the Action now install the pinned release v4.0.722 for your operating system and CPU (about 1.8 GB, 4.5 GB free needed while installing), check its SHA-512, resume an interrupted download and delete the archive. The Action caches it. `--joern-url` still works for a mirror (#139).
- Joern now runs on macOS without coreutils (`greadlink: command not found`).

## [1.6.1] - 2026-12-30
### Security
- Narrowed what the review AI can read to the diff and static report that are sent to it. Updating is recommended.
- Files that usually hold secrets (`.env`, key and credential files) are no longer sent to the LLM.

## [1.6.0] - 2026-12-17
### Added
- Secret rule `generic.stripe-key` (Stripe live secret and restricted keys, `sk_live_...`, `rk_live_...`). Also applies to Markdown documents and masks the value in the report (#74).
- Secret rule `generic.npm-token` (npm access tokens, `npm_...`). Also applies to Markdown documents and masks the value in the report (#78).
- `c-cpp` language profile for C and C++ (`.c`, `.h`, `.cpp`, `.cc`, `.cxx`, `.hpp`, marker `CMakeLists.txt`) with `c`/`cpp` code fences (#79).
- Code fence languages for every profile extension (#75) and an "Add a rule" checklist in `CONTRIBUTING.md` (#77). Thanks @Shubham-Mohite7.

## [1.5.2] - 2026-12-16
### Added
- A rule in `generic_rules.json` can list `suffixes` so that it applies to those file types only (#80). Thanks @ShashankS1011.
### Fixed
- `generic.tls-verify-disabled` also finds combined curl flags such as `-sk` and `-kL` (#85).
- `generic.os-command` also finds `shell=True` after a nested call (#84).
- `generic.dynamic-eval` no longer reports a function or method definition named `eval` or `exec` (#83).
- `generic.todo-security` no longer reports a TODO that mentions an author (#82).

## [1.5.1] - 2026-12-15
### Changed
- Release workflow: the `pypi` job no longer reports success when nothing was published. It runs only when the repository variable `PUBLISH_PYPI` is `true`, publishes through PyPI Trusted Publishing and fails if the version is not on PyPI afterwards. PyPI is not set up yet: the README installs through `npx` and `npm install -g pro-codewave`.
- Long analyzer functions and `git_ops` were split into smaller named steps; silent catches now name their reason. The report output is unchanged.
- The default GitHub API URL is read from one place.
- README Install section names `npm install -g pro-codewave`; `SUPPORT.md` and `CODE_OF_CONDUCT.md` added.

## [1.5.0] - 2026-12-15
### Added
- `pro-codewave --version` prints the installed version and exits without requiring a command.
- `shell` profile for shell scripts (`.sh`, `.bash`)
- Rule `generic.curl-pipe-shell`: a downloaded script piped straight into `sh`/`bash`/`zsh`, also through `sudo`
- Secret rules `generic.gitlab-token` (GitLab personal access tokens, `glpat-...`) and `generic.google-api-key` (Google API keys, `AIza...`). Both also apply to Markdown documents and mask the value in the report

### Changed
- Long functions were split into smaller ones; the report output is unchanged (checked against 1.4.1 on a real repository)
- `generic.curl-pipe-shell` also catches a download piped into `sudo sh`
- English contributor guide, issue forms and a `--format` / `NO_COLOR` section in the README
- Contributors can claim an issue by commenting `/assign`
- An unknown profile name now gives a clear error instead of being ignored

Thanks to MentalOfCrow (`--version`), Pradipta Ray (README `--format` and `NO_COLOR`) and Shubham Mohite (shell profile, Korean text of the new rule) and apexajay-rc (unknown profile names) for their contributions to this release.

## [1.4.1] - 2026-12-14
### Security (update if you use 1.4.0 or earlier)
Reviewing an untrusted repository (including a fork pull request) could run arbitrary code or send the diff and your LLM API key to another server.

### Changed: behavior change, read before upgrading
- The `.pro-codewave.yml` / `.json` inside the reviewed repository can no longer set commands or the LLM endpoint. It may set only `llm.model`, `llm.max_diff_chars`, `llm.provider: none` and the analyzer options `exts`, `severity`, `category`, `timeout`, `append_files` and a local `config`. Everything else is ignored with a warning.
- ESLint and Cargo Clippy run code from the project they analyze, so they are now skipped by default.
- **Output is now English by default.** For Korean use `--lang ko`, `PROCODEWAVE_LANG=ko`, `pro-codewave config set lang ko [--global]` or the Action input `lang: ko`. Scripts that match Korean output text must be updated.
- The unused `sinks` setting was removed. A config file that still has it keeps working.
- These changes ship as a patch release for the security fix, so `Cassiiopeia/pro-codewave@v1` picks them up.
- To keep the old behavior for a repository you trust, pass `--trust-repo-config` (Action input `trust-repo-config: true`, or `hook install --trust-repo-config`). To keep it for yourself only, move the settings to your user config (`pro-codewave config set ... --global`). Do not turn the flag on where fork pull requests are reviewed.

### Fixed
- Files planted in the repository (`procodewave/`, `runpy.py`, `sitecustomize.py`) could run through the GitHub Action, `npx`, git hooks or shell launchers
- LLM settings written as a YAML pair list bypassed the settings filter
- Executables committed to the repository, placed in its root or linked from its `node_modules/.bin` are not run
- Links pointing outside the repository are not read or written
- A `base` value or file name starting with `-` could be read as a command option
- `core.fsmonitor`, external diff and textconv programs from the repository's `.git/config` are not run
- SQL injection in a mapper XML was missed in repositories without `pom.xml` or Gradle files

## [1.4.0] - 2026-12-14
### 추가
- `pro-codewave config set|get|unset|keys`: 설정 파일을 편집하지 않고 옵션 변경
- README 영문·한국어 개편, 랜딩 사이트, SECURITY.md
### 수정
- pip 설치 없이 실행(`npx` 등)하면 Java 분석이 실패하는데도 "지적 사항 없음"으로 표시되던 문제
- 동봉 `sqlparse`·`soupsieve` 가 Python 3.9 를 지원하지 않던 문제
- 설정의 `fail_on` 이 `review` 종료 코드에 반영되지 않던 문제
- npm 패키지에 `__pycache__` 가 포함되던 문제
### 변경
- `fail_on` 을 설정해 둔 저장소는 `review` 가 그 등급 이상에서 exit 1 로 끝납니다 (`--fail-on none` 으로 해제)
- 릴리스 워크플로는 메이저 태그(`v1`)를 저장소 변수 `MOVE_MAJOR_TAG=true` 일 때만 옮깁니다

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
