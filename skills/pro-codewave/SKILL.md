---
name: pro-codewave
description: "Pre-commit / pre-PR diff review for side effects, defects and security risks (SQL/endpoint/Joern impact, sibling-handler checks). Use when asked to /pro-codewave, review my changes, check before commit or push, or set up pro-codewave config. Korean requests too: 커밋 전 검사, 사이드이펙트 확인, PR 올리기 전 리뷰, pro-codewave 설정 자동 생성."
---

# ProCodeWave: impact and side-effect review before a commit or PR

Check the current git working tree (or staged changes) for **side effects, functional defects and security problems before they are committed**. Print the result in the chat as Markdown; do not save it to a file.

Answer in the language of the user. The CLI prints English by default; add `--lang ko` (or set `pro-codewave config set lang ko --global`) for Korean.

## Scope

Judge within the module or product of the changed files; do not report code that belongs only to another module as missing. Heuristics are strongest for Java/Spring/MyBatis/JSP. For other languages rely on the generic diff checks and on searching siblings and impact.

## Procedure

1. **Run the local impact and static analysis**
   - At the repository root (`--staged` for staged changes only, `--commit <hash>` for one commit):
     ```bash
     pro-codewave check --pre-commit
     ```
   - For a PR or branch range: `pro-codewave check --base origin/main --head HEAD`.
   - If `pro-codewave` is not on PATH, or does not know an option described here (old install), install it yourself instead of asking the user: from the package root two levels above this SKILL.md (resolve symlinks) run `sh setup.sh --skip-joern` (Windows: `.\setup.ps1 -SkipJoern`; offline network: add `--offline` / `-Offline`).
   - The installed command is `~/.pro-codewave/bin/pro-codewave` (`%USERPROFILE%\.pro-codewave\bin\pro-codewave.cmd`). Without a package root (only the skill was copied) use `npx github:Cassiiopeia/pro-codewave review`.
   - If the index is missing or stale, suggest `pro-codewave init` or `pro-codewave update-index --sql-ep-only`, and continue with `git grep`.
   - Read all of the output: static warnings, the sibling call asymmetry and constant reference audit, the symbol index, and the impact paths `SQL <-> Java/Joern <-> Controller <-> JSP/JS`.

2. **Verify with evidence** (done when every warning and reached screen has a reason to be confirmed or discarded)
   - **Read in sections:** do not read long Java/JSP files whole. Find the line through the symbol index or a search and read about 40 lines on each side (140 at most).
   - **Compare sibling handlers:** when sessions, permissions, keys, masking, expiry or approver mapping changed, check the same controller, cloned JSPs and sibling endpoints (old and new screens, create/update/export paths).
   - **Search the whole repository only when the condition applies (`git grep`):**
     - `web.xml`, filters, interceptors or Spring Security changed: trace excluded URLs and what they apply to.
     - Input is unescaped before saving, or a raw column changed: check that existing screens printing that column escape it.
   - **Old versus new:** using `git diff HEAD`, do not report formatting or initialization that this change did not alter.

3. **Four self-rebuttal gates.** Without evidence, discard the finding.
   1. **Parent guard:** is the omission in a JSP fragment already handled by `<c:if>` / `<c:when>` in the parent?
   2. **New field is read:** is the new DTO getter actually called by export, scheduler or query code?
   3. **Cloned handlers:** was a change to a branch key, session lookup or validation missed in a cloned screen or sibling API?
   4. **Real user flow:** does it reproduce through actual menu clicks and form submits, not developer shortcuts (F12 console fetch, typing a URL)?
      - **Exception:** keep a security defect that reproduces only by tampering with request parameters. State the code evidence that no server layer (filter, interceptor, service) overwrites or validates the value from the session.

4. **When fixing a defect, do not leave others behind**
   - Check the whole method (entry, processing, fallback, return), not only the entry guard: null or initial values that survive can break the fallback and return paths.
   - Open the methods the fixed method calls (utilities, DAOs, external processes such as `ProcessBuilder`) and check what `null` or `""` does there.
   - Use `git grep` for similar methods in the same class, parallel modules and sibling paths (`Controller → Service → DAO`) and compare their guards.
   - Re-run `pro-codewave check --pre-commit` and the related tests until no asymmetry or warning remains.

## Local review before a PR

Compare the branch with the default branch before opening a PR or pushing. Without `.pro-codewave.yml` the profile is detected from the changed files, and missing external tools are skipped.

```bash
pro-codewave review                         # merge-base range (Markdown)
pro-codewave review --staged                # staged changes only
pro-codewave review --llm --fail-on high    # with LLM, exit 1 on high or above
pro-codewave review --format sarif --output procodewave.sarif
pro-codewave profile detect                 # detected profile and analyzers
pro-codewave hook install                   # pre-push hook (does not block unless --fail-on says so)
```

- Without PATH use `npx github:Cassiiopeia/pro-codewave review`. Do not use `python -m procodewave`: it can import files of the folder under review.
- A note that repository settings were ignored, or that ESLint / Cargo Clippy were skipped, is expected. Add `--trust-repo-config` **only when the user explicitly asks**: it lets the repository run code.
- Confirm or discard each finding with the four gates before reporting it.

## Output format (fixed order, in the user's language)

```markdown
Review result: [N functional defects or side effects, M security defects found]
(if none: `Review result: [no notable defects]`)

## 1. Change and impact summary
- Changes: 1-3 lines on the changed files, methods and SQL
- Reached screens and call paths: SQL/tables, Joern callers, controller/screen URLs confirmed by `pro-codewave check`

## 2. Defects and side effects
### [Defect 1] Title (functional | side effect | security)
- **Severity**: CRITICAL | HIGH | MEDIUM
- **Location**: `path:line`
- **Cause**: the code and why it breaks
- **Impact**: affected screens, APIs, exports, tables
- **Fix**: code and sibling files to change before committing
- **How to verify**:
  - (visible in UI/API) preconditions, 2-4 real user steps, expected versus actual
  - (security tampering) preconditions, normal request, parameter and value to change, expected rejection versus actual
  - (internal only) state `not verifiable from outside` and give a unit-level check

## 3. Regression check
- **Target**: the working feature or screen connected to this change
- **Steps**: 2-4 real user steps
- **Expected**: the normal state seen on screen, response, log or database

## 4. Security check before commit
- SQL injection (`${}`/`$var$`), XSS (`.html()`, `${}`), permission or target tampering, authentication bypass, sensitive data exposure: write `none` when not applicable
```

## Generating the config (agents)

When `.pro-codewave.yml` is missing or the user asks for settings:

1. Check language, build skeleton and extension ratio with `pro-codewave profile detect`.
2. Read `config.example.yml`; its comments explain each key.
3. Browse the repository (vendored, generated and build paths, installed tools, default branch) and draft `analyzers`, `exclude` and `fail_on`.
4. Show the draft to the user.
5. Save it only after approval.

To change one key do not edit the file: use `pro-codewave config set <key> <value>` (`config keys` lists them, `--global` for the user config, `config unset` to revert).

- Never write secrets to any file. `llm.api_key_env` holds only the **name** of an environment variable.
- Personal settings (LLM provider, local paths) belong in the uncommitted user config `~/.pro-codewave/config.json`. `pro-codewave config show` prints the merged result.
