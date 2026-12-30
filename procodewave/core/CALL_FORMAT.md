# Call graph result format (#130)

One shape for every engine and language. Source: `procodewave/core/callgraph.py` (`FORMAT_VERSION`).

```
engine (Joern, Dart analysis server, ...) > functions, raw calls, class parents > link_calls() > CallGraph
```

| Who | Writes | Does not write |
|---|---|---|
| Engine (`engines/`) | `Function`, `RawCall`, class parents, `not_checked` | certainty |
| Core | `link_calls()` (certainty), tracing, JSON | language names |
| Language adapter (`analyzers/<language>/`) | `EntryPoint`, rules | its own tracing or certainty |

## What an engine must fill
| Field | Rule |
|---|---|
| `Function.id` | unique in the graph; never the short name |
| `Function.file` | repository relative, `/` separators |
| `Function.line`, `end_line` | needed to map changed lines to functions |
| `Function.owner` | full class name, `''` for top level functions |
| `RawCall.candidates` | every definition in the repository the call may reach |
| `RawCall.receiver` | `None` no receiver, `''` type unknown, else the type |
| parents | class > direct base classes and interfaces |

## Certainty
| Case | Result |
|---|---|
| receiver type unknown (even with one candidate) | uncertain, `unknown-receiver-type` |
| several candidates that are not one declaration and its overrides | uncertain, `unrelated-candidates` |
| definition reported as a call of itself | dropped |
| otherwise | certain |

Uncertain calls are never evidence for a finding and never part of a path to an entry point.
When a part could not be traced, add a sentence to `not_checked`; do not fall back to text search silently.

## Using the Joern engine
`procodewave.engines.joern.build_call_graph(repo_root, language)` with `python`, `java`, `kotlin`, `c`, `javascript`, `csharp`.
Set `PROCODEWAVE_JOERN_BIN` to use a Joern outside `~/.pro-codewave/tools`. Source files are copied (links skipped), never run.
A failure returns an empty graph with `not_checked`.
