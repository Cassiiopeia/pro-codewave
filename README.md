<div align="center">

<img src="https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/hero.en.png" alt="ProCodeWave: see how far a one-line change spreads, before you commit" width="100%">

**Read a git diff, find risky patterns, missed sibling changes and SQL → Java → UI impact paths, before you commit.**

A CLI, GitHub Action and agent skill. No server, no API key (LLM review is optional). Deepest on Java / Spring / MyBatis / JSP.

[한국어](README.ko.md) | **English** | [Website](https://cassiiopeia.github.io/pro-codewave/)

[![CI](https://github.com/Cassiiopeia/pro-codewave/actions/workflows/ci.yml/badge.svg)](https://github.com/Cassiiopeia/pro-codewave/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/Cassiiopeia/pro-codewave?label=release)](https://github.com/Cassiiopeia/pro-codewave/releases) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) [![Docs](https://img.shields.io/badge/docs-site-4f46e5)](https://cassiiopeia.github.io/pro-codewave/)

</div>

## Get started

```sh
npx github:Cassiiopeia/pro-codewave review --working
```

Run it in the git repository you want to check. Nothing to install first (Node.js 18+, Python 3.9+).

| I want to… | Run this |
|---|---|
| Check my changes before committing | `pro-codewave review --working` |
| Check the branch before opening a PR | `pro-codewave review` |
| Trace call graphs (Java web, Joern) | `pro-codewave init`, then `pro-codewave check` |
| Check automatically on push | `pro-codewave hook install --fail-on high` |
| Ask an LLM as well | `pro-codewave review --llm --llm-engine claude-cli` |
| Have my agent do it | `npx skills add Cassiiopeia/pro-codewave`, then ask it to review before committing |
| Comment on team PRs | [GitHub Action](#github-action) |

![Terminal: the review command reports a SQL injection risk in a MyBatis mapper](https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/demo.gif)

Output is English. For Korean run `pro-codewave config set lang ko --global` ([Language](#language)).

`review` chooses its output with `--format auto|text|md|json|sarif` (default `auto`):

| `--format` | Prints |
|---|---|
| `auto` | Colored text when standard output is a terminal. Markdown when the output is piped or redirected, written with `--output`, or `--llm` is on. |
| `text` | The text view even when piped or written to a file. Colored whenever standard output is a terminal, including when writing with `--output` from a terminal. |
| `md` | The Markdown report |
| `json` / `sarif` | JSON or SARIF for scripts and code scanning, never colored |

Set `NO_COLOR` to any value to turn colors off in the text view, for example `NO_COLOR=1 pro-codewave review --working`.

## What you get

| Feature | What it does |
|---|---|
| Risk patterns | SQL injection, XSS, leaked secrets, shell execution, disabled TLS verification, missing null guards |
| Sibling checks | Flags a change that sibling handlers or files were expected to get too (reported as low severity) |
| Impact paths | Follows a changed SQL statement or method to DAO, controller and screen |
| Version rules (Python) | Six rules: a call that breaks on the library or server version your repository uses, with the official page. Objects passed in as arguments are not followed |
| Extra analyzers | Runs ruff, bandit, eslint, gosec, clippy, semgrep or your own command when installed |
| Outputs | Terminal, Markdown, JSON, SARIF, PR comment, inline review, issue |
| Options by command | `pro-codewave config set <key> <value>`, no file editing |

![A changed SQL line traced through the DAO and controller to a screen](https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/impact.en.png)

## Language support

| Target | Level |
|---|---|
| Java · Spring · MyBatis · JSP | SQL injection, XSS, null guards, sibling call asymmetry, SQL ↔ DAO ↔ Controller ↔ screen tracing |
| Python · JS/TS · Go · Rust | Secrets, risky APIs, TLS verification off, plus installed linters |
| JavaScript · TypeScript | An async function used as a condition, and a call to another file whose error the surrounding `catch` cannot see (two cases of a missing `await`, nothing else). In 69 places where a past commit added an `await`, they would have found none. Needs Node.js; without it only this check is skipped. The first run downloads TypeScript 5.9.3 (about 20 MB) from the npm registry. On 18 real projects they reported 3 findings, all real: too few to state a precision. Request values written as HTML: off by default |
| Kotlin (Android) | Exported components passing outside input to a dangerous call, unsafe WebView settings, leaked screens, `runBlocking` on the main thread, coroutines nothing cancels. Needs an `AndroidManifest.xml`; miss rate not measured |
| C# | Disposable framework objects that are never disposed and `async void` that a caller moves past; callers, ASP.NET routes and Unity messages of changed functions. Reads source only (no restore or build). Needs a .NET SDK 8+: `python -m procodewave.engines.dotnet_sdk` |
| C/C++ | Leaks, double free, use after free, buffer overflow and format argument count inside one function (needs `cppcheck`). Two cross-file rules are [off by default](#cc-rules-across-files) |
| Dart · PHP · Ruby · Swift · Shell · others | Secrets and common risk patterns (no dedicated analysis) |

A change that mixes languages runs every matching analyzer. Java web analysis is picked for Java files, MyBatis/iBatis mapper XML, or repositories with `pom.xml` / a Gradle build file.

## When it is not a fit

- These are heuristics: expect false positives and misses. It does not replace a human review.
- SQL-to-screen impact paths are for Java web projects only.
- Python 2 code is reported as a syntax error.

### Rules do not find logic bugs

Rules match known patterns. They do not follow what the code is meant to do. On 16 real Python bug fixes (the holdout half of [`bench/`](bench/README.md), not used to choose the rules) the rules found none. In 1.8.0 the judged findings on that half went from 243 to 2 and findings in test files from 2152 to 43, which is less noise, not more bugs found. Both remaining judged findings are wrong. The other half was used for tuning.

To have a change read for logic errors, turn on the [AI review](#llm-review): `pro-codewave review --llm`. On 25 changes that brought a real bug (Python, Java, JavaScript/TypeScript and private Flutter code, run once after the method was fixed) it found 15, and 19.5 with [reading the code itself](#reading-the-code-itself-claude-cli-off-by-default) turned on. It still misses bugs.

### Accuracy

The **whole code** of 4 public projects was scanned and each finding compared with the code (2026-12, judged on samples, miss rate not measured).

| Project | Findings (before → after tuning) | Verdict on what remains |
|:--|--:|:--|
| flask | 9 → 3 | 2 config-file executions (intended), 1 test key (low) |
| express | 2 → 2 | XSS example strings in tests (low) |
| gin | 5 → 5 | 1 test certificate, 4 in test code (low) |
| macrozheng/mall | 794 → 88 | 84 `order by ${…}`: the shape to check, though all values are constants here. 4 missing calls: 3 false, 1 worth a look |

**The sibling-call check has many false positives, so it is reported as low.** Normal runs look only at changed lines, so you see far fewer findings. Add a `pro-codewave:ignore` comment to skip an intended line.

### Speed

Measured on synthetic Java/MyBatis projects (Apple Silicon Mac, no Joern):

| Files | First index | Re-index | Review | Peak memory |
|--:|--:|--:|--:|--:|
| 1,000 | 0.3 s | 0.1 s | 1.0 s | 31 MB |
| 10,000 | 1.8 s | 0.6 s | 2.9 s | 44 MB |

On [macrozheng/mall](https://github.com/macrozheng/mall) (524 Java files, 76 mappers): index 1.7 s (38 MB), last commit 0.4 s, 10 commits changing 386 files about 20 s (43 MB).

## Install

`npx` needs no install. Install from npm (also runs `npx pro-codewave review --working`):

```sh
npm install -g pro-codewave
pro-codewave --version
```

Or from a clone, which also sets up the optional Joern call graph:

```sh
git clone https://github.com/Cassiiopeia/pro-codewave.git && cd pro-codewave
sh setup.sh --skip-joern          # Windows: .\setup.ps1 -SkipJoern
export PATH="$HOME/.pro-codewave/bin:$PATH"
pro-codewave doctor
```

Options: `--install-hooks` · `--install-repo-hooks <repo>` · `--offline` (only the bundled `wheels/`) · `--home <dir>`. Joern is optional and downloaded with JDK 21 when `--skip-joern` is omitted.

As an agent skill (Claude Code, Codex, Cursor and others):

```sh
npx skills add Cassiiopeia/pro-codewave   # then ask: "review before I commit"
```

## Settings

Defaults → `~/.pro-codewave/config.json` → the repository's `.pro-codewave.yml`, each overriding the one before. Change them with commands:

```sh
pro-codewave config keys                    # list keys, choices and defaults
pro-codewave config set fail_on high        # this repository: exit 1 on high or above
pro-codewave config set llm.engine claude-cli --global   # all repositories on this PC
pro-codewave config get fail_on             # effective value
pro-codewave config unset fail_on           # back to the default
```

![Terminal session setting fail_on and exclude with config set](https://raw.githubusercontent.com/Cassiiopeia/pro-codewave/main/assets/config.png)

Comments in the YAML file are kept. Without `pyyaml` a new file is written as `.pro-codewave.json`. Every option is described in [config.example.yml](config.example.yml); `config show` prints the merged result.

### Language

English is the default; Korean is built in.

| How | Scope |
|---|---|
| `--lang ko` | one command |
| `PROCODEWAVE_LANG=ko` | shell or CI job |
| `pro-codewave config set lang ko --global` | all your repositories |
| `pro-codewave config set lang ko` | this repository, for everyone who reviews it |
| Action input `lang: ko` | one workflow |

The first one set in this order wins: `--lang`, `PROCODEWAVE_LANG`, the repository file, the user config. Adding a language means adding one file in `procodewave/locales/`.

### C/C++ rules across files

Two rules follow a pointer through other files (they need Joern): a pointer used after another function freed it, and memory returned by another function that is never freed. They are **off by default**: on six public projects they reported nothing at all, and so far they have only caught errors planted on purpose, while each run parses the whole repository. To turn them on, in `~/.pro-codewave/config.json`:

```json
{"analyzers": [{"name": "c-cpp", "cross_file": true}, "generic"]}
```

### Python rules

By default `ruff` and `bandit` run a fixed list of rules that name a failure or a concrete risk (undefined name, broken format string, `shell=True`, unsafe YAML load). Of your project's `ruff` settings only `builtins` is read (Python 3.11 or newer; `_` is always known), style rules are off and `bandit` skips test files. Rules your installed version does not know are left out and listed in the report. The lists and the reason for each rule are in [`presets.py`](procodewave/analyzers/presets.py).

To get style rules and the full `bandit` set back, set the commands in `~/.pro-codewave/config.json`. `ruff` then follows your project's configuration:

```json
{"analyzers": [
  {"name": "ruff", "cmd": ["ruff", "check", "--no-cache", "--output-format", "sarif"]},
  {"name": "bandit", "cmd": ["bandit", "-q", "-f", "sarif"]},
  "generic"
]}
```

The list replaces the default analyzers, so name every one you want. The same entries work in `.pro-codewave.yml` with `--trust-repo-config`.

### Untrusted repositories

The repository being reviewed cannot choose what runs or where your code goes. These keys in its `.pro-codewave.yml` are **ignored with a warning**: analyzer `cmd` and other analyzer options outside `exts`, `severity`, `category`, `timeout`, `append_files` and a local `config`; every `llm` key except `model`, `max_diff_chars` and `provider: none`. Put them in your user config (`config set … --global`), or pass `--trust-repo-config` (Action input `trust-repo-config`) for a repository you trust. Do not turn it on where fork pull requests are reviewed.

ESLint and Cargo Clippy execute code from the project they analyze (`eslint.config.js`, `build.rs`), so they are **skipped** unless you pass `--trust-repo-config` or set their `cmd` in your user config. Without the flag, files that link outside the repository are not read and tools from the repository's `node_modules/.bin` are not run.

### LLM review

| Engine | Authentication | Access |
|---|---|---|
| `api` (default) | `ANTHROPIC_API_KEY` · `OPENAI_API_KEY` · `PROCODEWAVE_LLM_API_KEY` | sends the diff only |
| `claude-cli` | logged-in Claude Code | sends the diff only; runs with no tools |
| `codex-cli` | logged-in Codex (tested with 0.177.4) | sends the diff only; file and command tools turned off |

The `api` engine uses `claude-sonnet-5-6` (provider `anthropic`, the default) or `gpt-6.2-sol` (provider `openai`); set another with `pro-codewave config set llm.model <name>` or `--llm-model <name>`. For an OpenAI compatible server, a local model included, set the provider to `openai`, its address in `llm.base_url` (your user config or `--llm-base-url`, never the repository's) and its model in `llm.model`; no API key is needed there.

`copilot-cli` uses your GitHub Copilot sign-in and needs no API key: see [Copilot in GitHub Actions](#copilot-in-github-actions).

Unless you turn on reading (below), no engine can open files of the repository or of your computer. Files that usually hold secrets (`.env`, key and credential files) are left out of what is sent.

### Reading the code itself (off by default)

`claude-cli` opens files with its own reading tools. `api`, `codex-cli` and `copilot-cli` get no tools: they write which lines, text or folder they want to see and procodewave answers from the same masked files. `claude-cli` falls back to that when it cannot open files. The measurement below is for `claude-cli` with its tools only.

`pro-codewave config set llm.read_code true --global` turns it on; in the GitHub Action use the `read-code: 'true'` input. A repository's config cannot turn it on. **What goes to the model** then: the diff, the static report, commit metadata and the parts of the reviewed files it reads, with secret files left out and secret values masked.

**What it reads.** A temporary copy of the tracked text files of the reviewed commit (or index, or working tree), without secret files and links and with secret values masked. Only `Read`, `Grep` and `Glob` inside that folder; the copy is removed afterwards.

**Measured.** 36 changes not used to build it: 25 that brought a real bug, 11 without a known one. Each value is the average of two runs; two judges, the same model family as the reviewer.

| | diff only | with reading |
|---|---|---|
| bugs found, of 25 | 15.0 | 19.5 |
| findings both judges rejected (changes with a bug) | 4 | 1 |
| findings on the 11 changes without a known bug | 5.5 | 9.5 |
| of those, rejected | 2 | 1 |

**Limits.**

- It still misses bugs: 5.5 of 25 on average here. It does not replace a human review.
- A change without a bug can get more findings than before.
- No difference was seen on JavaScript/TypeScript.
- **Much more of your code is sent to the model than the diff.**
- About 30 times the input tokens (mostly cached) and about 100 seconds per change, up to about 4 minutes.
- The folder boundary rests on Claude Code's own permission check, not on an operating system sandbox. It was checked with real Claude Code on macOS and Windows.
- If `claude-cli` cannot open files (a login that needs your Claude settings, an old version), it asks for them in text instead; if that fails too, the review is made from the diff and the last line says why.

## GitHub Action

### Copilot in GitHub Actions

An AI review of pull requests with the workflow's own token, no API key. Off unless you turn it on:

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

- **What is sent**, to GitHub Copilot: the review instructions, the commit metadata, the static report and the diff, plus the parts of files it asks for when `read-code` is on. Secret values are hidden and files that usually hold secrets are left out. The CLI runs with no tools, no MCP servers and no instruction files, in an empty folder.
- **Training**: on a personal Copilot plan GitHub may use this content to train its models unless you turn that off in [Copilot settings](https://github.com/settings/copilot). The first pull request with Copilot on says so once.
- **Money**: each review spends your Copilot allowance (the CLI counted 1 premium request per review in our runs; GitHub meters usage in AI credits), on `push` events too. **A personal account can be charged** if you have set a budget for [additional usage](https://docs.github.com/en/copilot/concepts/billing-and-usage/individuals/billing); to stop at the limit, see [budgets](https://docs.github.com/en/billing/how-tos/set-up-budgets).
- **Organizations**: the usage is billed to the organization, so Copilot is not called there unless you add `copilot-organization-billing: 'true'`.
- **Model and quality**: Copilot chooses the model (`llm-model` is ignored), and small models were chosen in our runs. We have not measured how good these reviews are. How many reviews Copilot Free covers per month is unknown: GitHub does not publish the number.
- **When the allowance runs out** the comment carries the rules result and says so. The pull request does not fail and nothing else is used instead.
- **Pull requests from forks** get the rules result only: their token cannot use Copilot, and pro-codewave does not call it for them. Do not run this action under `pull_request_target` on fork code.


PR comment:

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

Review issue on release or deployment:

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

| input | Description |
|---|---|
| `github-token` | Token for comments and issues (default `github.token`) |
| `mode` | `auto` · `comment` · `issue` |
| `issue-when` | `findings` · `always` |
| `label` | Label for created issues |
| `base` / `head` | Range (inferred from the event) |
| `fail-on` | Fail the job at this severity or above |
| `install-joern` | Better call graphs, slower. Downloads Joern (about 1.8 GB) and caches it |

All inputs are in [action.yml](action.yml). Without Joern a `git grep` fallback is used. For LLM review pass the secret as `llm-api-key`.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `PROCODEWAVE_HOME` | `~/.pro-codewave` | venv, tools and cache |
| `PROCODEWAVE_JAVA_HOME` | auto | JDK for Joern |
| `PROCODEWAVE_JOERN_BIN` | auto | joern executable |

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) · [CHANGELOG.md](CHANGELOG.md) · [SECURITY.md](SECURITY.md) · [SUPPORT.md](SUPPORT.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [Issues](https://github.com/Cassiiopeia/pro-codewave/issues)

```sh
python -m unittest discover -s tests
```

<!-- version-section -->
## Latest version : v1.11.0 (2026-12-31)

[Version history](CHANGELOG.md)

---

<div align="center">

**MIT License** · README images are rendered from real output by [`assets/render.py`](assets/render.py)

</div>
