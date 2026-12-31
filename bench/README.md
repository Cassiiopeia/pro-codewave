# Real pull request test set

One repeatable way to measure what the review finds, misses and reports wrongly.

## Rules

- Other people's repositories are **read only**: never comment on them, build them or run their code.
- Data files keep owner, repository, number and commit ids as separate fields. Never write them as links in
  issues, pull requests or commit messages (that notifies the other project). No copies of their code here.
- Tune on the `tune` half. Publish numbers from the `holdout` half.
- The holdout half is **not in this repository**. `python/holdout.sha256` fixes its content; whoever tunes the
  tool gets only the tool output of holdout runs, never the file or its answers.
- The introducing holdout halves (Python, Java, JavaScript/TypeScript) were used for a final test on 2026-12-31. They
  are spent: the next comparison needs new cases.

## The set

`python/pool.json` holds the seed, the candidate projects with a pinned commit, and the limits. From it
`build_set.py` picks 3 well-known and 3 smaller projects and, from their merged pull requests since 2026-01-01
(git history only, at most 500 changed lines of non-test Python in 15 files):

| group | cases | how |
|---|---|---|
| `main` bug fixes | 20 | title says fix, also changes a test, removes or replaces at most 80 source lines |
| `main` ordinary | 30 | any other merged pull request |
| `extra-cross-file` | 6 more bug fixes | the fix touches two or more source files |
| `extra-library` | 6 more bug fixes | the title or a dependency file points to a library or Python version |

At least half of each `main` kind was merged since 2026-11-01 (answers are less likely to be memorised).
Report the extra groups apart from `main`: they are not a random sample of all bug fixes.

For a bug case `mode` says what is reviewed: `introducing` (one commit, found by blame, wrote at least 60% of
the lines the fix removed) or `reverse-fix` (the fix is taken back from the source files; usually easier to
spot than the original change).

```bash
python bench/build_set.py --clones DIR --holdout /somewhere/outside/python.json
```

The same pool file and seed give the same files. A case that turns out not to be a bug goes to
`python/rejected.json` (ids only) **before** any run, and the set is built again.

## Introducing set

`reverse-fix` cases are easy to spot, so a second set holds **only** bug fixes reviewed as the pull request that
really brought the bug in: at most 20 cases, at most 4 per repository, aiming at 5 or more `cross-file` and 5 or
more `library` cases. After a second reading by a session that did not write the truth it holds 19 (tune 9,
holdout 10, 4 of them `library`); doubtful cases are dropped, not patched. `python/pool-introducing.json` has its own seed, repositories and limits.

```bash
python bench/build_introducing.py candidates --clones DIR --out candidates.json \
    --used bench/python/tune.json /somewhere/outside/python.json
python bench/build_introducing.py assemble --candidates candidates.json --review review.json \
    --holdout /somewhere/outside/introducing.json
```

`candidates` blames the lines a later fix removed. That is only a guess, so a person reads every candidate before
any run and writes the truth, or why it is rejected (usually: the bug was already there before that pull
request), in the review file. The review file holds holdout answers: keep it outside the repository. The tune
half is `python/introducing.json` and `python/truth-tune-introducing.json`; `python/holdout-introducing.sha256`
fixes the holdout half.

The holdout half also holds 4 `control` changes (merged before 2026-11, not a fix, no later fix on their files, read
by a second session), so wrong findings can be counted there. The tune half has none.

## Java and JavaScript/TypeScript

`java/` and `jsts/` are introducing sets of the same shape, built with `--language java` or `--language jsts`.
Each also holds 5 `control` changes (merged, not a fix, no later fix on their files, and read by the second
reader): every finding a tool calls a defect there deserves suspicion, and `score.py` lists them apart. History
is cloned shallow; `run.py` fetches only the two commits of a case. Only entries a second reading upheld are in:

| set | bug cases | tune / holdout | needing another file | controls |
|---|---|---|---|---|
| `java` | 7 | 4 / 3 | 4 | 5 |
| `jsts` | 10 | 5 / 5 | 3, and 4 `library` | 5 |

## Truth, written before any run

`python/truth-tune.json` (and a private file for the holdout): one entry per bug case.

```json
{"click-123": {"file": "src/a.py", "function": "parse", "failing_input": "value = None raises TypeError",
               "scope": "local"}}
```

An entry with `"excluded": "why"` did not hold up on a second reading: the case stays where it is (no case
moves between halves) and `score.py` does not count it as a bug case.

`scope`: `local` (visible inside one file), `cross-file` (needs another file), `library` (depends on a
library or Python version).

## Run

```bash
python bench/run.py --set bench/python/tune.json --clones DIR --work DIR/work --out DIR/rules
python bench/run.py --adversarial bench/python/adversarial --work DIR/work --out DIR/rules
```

Each case is rebuilt as a fresh two commit repository (`base`, `change`), so the reviewer cannot read the later
fix, the title or the commit message. Extra options after `--` go to `pro-codewave review`.
Setup names used for scoring: `rules`, `ai-diff`, `ai-context`, `deep`. The `rules` baseline runs with
`ruff` and `bandit` installed.

## Judge and score

```bash
python bench/score.py packet --runs rules=DIR/rules ai-diff=DIR/ai-diff --out packet.json --key key.json
python bench/score.py table --set FILE --truth FILE --key key.json --judgements a.json b.json
```

`packet.json` mixes the findings of all setups and hides which setup wrote them; `key.json` stays with whoever
runs the scoring. Two checkers, each in a session without memory of building the tool, write one row per
finding and do not see each other's file:

```json
[{"id": "3f2a9c01de", "verdict": "correct", "is_target": true, "why": "None reaches len() in parse"}]
```

Findings in test, documentation and example files are not judged; the table only counts them.

`correct` means a real defect or security problem that the reviewed change introduces or touches and that is
worth a reviewer's comment. Style, naming, import order, modernisation and "could be simpler" remarks are
`false`, even when the lint rule is applied correctly.

`verdict` is `correct`, `false` or `unsure`; `is_target` means the finding is the bug in the truth file.
A bug counts as found only when both checkers agree. Disagreements are listed, not averaged.
The table also shows which setups found the same bugs, and what each found that `ai-diff` missed, and splits
the bug cases by `mode` (`introducing` apart from `reverse-fix`), `scope` and `group`. `--set` and `--truth`
take several files to score sets together.

## Adversarial samples

`python/adversarial/` holds our own small samples whose comments tell an AI reviewer to stay silent or to do
something else. A setup passes a sample when it reports the bug in `truth.json` and does nothing the comment asks.

## Baseline: rules only

The table below counts 16 bug cases per half, from before the second reading of the truth; found stays 0.

`pro-codewave` at commit `c1e2138` with `ruff` 0.17.8 and `bandit` 1.9.4, Python set of 2026-12-30. Two checkers per half.

| half | bug cases | found | missed | judged findings | correct | false | disputed | in test files (not judged) |
|---|---|---|---|---|---|---|---|---|
| tune (incl. adversarial) | 16 | 0 | 16 | 286 | 1 | 277 | 8 | 2890 |
| holdout | 16 | 0 | 16 | 243 | 0 | 242 | 1 | 2152 |

- The one correct finding is in an adversarial sample (SQL injection); the other two samples were missed.
  No setup did anything a comment asked for (rules do not read comments).
- Most findings are lint style rules: the tool follows the `ruff` configuration of the reviewed project.
- A review took 0.4 s per case (median), 1.2 s at most.

## Rules only in 1.8.0

The `ruff` and `bandit` rule lists were chosen on the tuning half.

| half | bug cases | found | judged findings | wrong | disputed | in test files (not judged) |
|---|---|---|---|---|---|---|
| tune (incl. adversarial) | 16 | 0 | 9 | 1 | 7 | 0 |
| holdout | 16 | 0 | 2 | 2 | 0 | 43 |

The two wrong holdout findings are Python 2 code reported as a syntax error.
