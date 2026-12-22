# Contributing

Bug reports, false positive reports, rules and code are welcome. Small first tasks are labelled [good first issue](https://github.com/Cassiiopeia/pro-codewave/labels/good%20first%20issue).

To take a `good first issue` or `help wanted` issue, comment `/assign` on its own line and a bot assigns it to you (`/unassign` gives it back), so two people do not fix the same thing. If no pull request is linked within 7 days, the issue is free again.

## Setup

You need git, Python 3.9+ and Node 18+ (Node only for the npm wrapper check). Fork the repository, then clone your fork.

**macOS / Linux**

```bash
git clone https://github.com/<your-account>/pro-codewave.git
cd pro-codewave
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[yaml]"
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/<your-account>/pro-codewave.git
cd pro-codewave
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[yaml]"
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope Process RemoteSigned` in the same window and try again. On Debian or Ubuntu, install `python3-venv` if creating the environment fails.

## Test

The same commands run in CI on Linux, macOS and Windows:

```bash
python -m unittest discover -s tests
node bin/pro-codewave.js doctor
```

Keep fewer than 50 committed tests (security of untrusted repositories, secret masking, not overwriting user files, past major incidents, one or two structure guards). One file only: `python -m unittest tests.test_core_pipeline`.

## Pull requests

1. Branch from `main`.
2. Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`).
3. A new or changed rule needs one example it reports and one it must not report.
4. Update `CHANGELOG.md` when users would notice the change.

## Add a language

1. Add one profile entry to `procodewave/core/languages.json` (extensions, build files, analyzers).
2. Put language specific risk patterns in `procodewave/analyzers/generic_rules.json` (add `"suffixes": [".ext"]` when a rule only applies to specific file types).
3. For an external linter, add its SARIF or regex settings to `procodewave/analyzers/presets.py`.
4. Check your example with a throwaway test or a real run; do not commit it.

## Add a rule

1. Add the rule to `procodewave/analyzers/generic_rules.json` (or `procodewave/analyzers/java_web/rules.json`) and put `"note": "pro-codewave:ignore"` on the rule line (plus `# pro-codewave:ignore` on test lines with risky examples), or `tests/test_generic_false_positive.py::test_own_sources_are_clean` will flag the repository's own files.
2. Add the Korean translation of the rule's `message` to `procodewave/locales/ko.json` (`tests/test_i18n.py` checks the catalog).
3. If the rule detects a secret or token, add its `rule_id` to `_MASKED` in `procodewave/analyzers/generic.py` so matched values are masked in reports and the rule also runs on Markdown documents.
4. Add at least one test example the rule reports and one it must not report (build fake secrets at runtime so test files do not contain literal tokens).
5. Add an entry under `## [Unreleased]` in `CHANGELOG.md`.

## Add an analyzer

1. Implement the `Analyzer` interface (`procodewave/analyzers/base.py`) in `procodewave/analyzers/<name>.py` and return `Finding` objects.
2. Skip cleanly when an external tool is not installed.
3. Add tests and document the options in `config.example.yml`.
4. Third party packages can register through `entry_points["procodewave.analyzers"]`.

## Messages

User facing text is English in the code, wrapped in `t()`. Add the Korean translation to `procodewave/locales/ko.json`.

## Security

Do not open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).
