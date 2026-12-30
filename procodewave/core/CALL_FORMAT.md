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
| `RawCall.is_closed_set` | candidates are alternatives of one definition (C platform builds) |
| `Function.unit`, `depends` | package or project, and unit > units it depends on. Fill `depends` only when all of them are known: one missing reference drops real targets, so leave `depends` empty then (nothing is dropped) |
| `Function.line` base | 1-based for every language (the engine corrects its frontend) |
| parents | class > direct base classes and interfaces |

`CallGraph.parents` is also read by the AI review material to show parent and sibling implementations. Set it to the class parents (`{}` when there are none). Leave it `None` when the engine does not report inheritance: the material then says "not checked" instead of "none".

The AI review picks a tracer by file suffix in `engines/tracers.py`; a new language is added there.

## Certainty
| Case | Result |
|---|---|
| receiver type unknown (even with one candidate) | `uncertain`, `unknown-receiver-type` |
| several candidates that are not one declaration with its overrides, nor a closed set | `uncertain`, `unrelated-candidates` |
| several candidates that are (overrides, implementations, platform builds) | `one_of` |
| one candidate | `certain` |
| definition reported as a call of itself | dropped |
| no unit contains both the caller's and the target's unit (itself or through `depends`) | that candidate dropped |

`uncertain` is never evidence and never part of a path to an entry point. `one_of` is followed, is given to the AI as
"one of N possible targets", and a finding resting on it has to say so.

When a part could not be traced, add a sentence to `not_checked`; do not fall back to text search silently.

## Using the Joern engine
`procodewave.engines.joern.build_call_graph(repo_root, language)` with `python`, `java`, `kotlin`, `c`, `javascript`, `csharp`.
Set `PROCODEWAVE_JOERN_BIN` to use a Joern outside `~/.pro-codewave/tools`. Source files are copied (links skipped), never run.
A failure returns an empty graph with `not_checked`.

## Dart engine
- `engines/dart.py`: Dart analysis server (call hierarchy), since Joern has no Dart support.
- Fills the same `Function`, `RawCall`, parents, `unit` and `depends`; certainty stays in the core.

## C# engine
- `engines/roslyn.py`: Roslyn from the user's .NET SDK, source text only (no restore, build or MSBuild). The walker in `engines/roslyn_walker/` is built once on the user's machine, without packages.
- Fills `is_closed_set` when the compiler bound the call. Interface and override fan-out only for declarations in the repository, never for `base.X()` or framework members.
- `unit` is the nearest project file, `depends` its `ProjectReference`s (read as XML). If any reference in the repository is unknown (needs evaluating, points outside the sources, or `.props`/`.targets` add references), `depends` stays empty.

## TypeScript engine (JavaScript and TypeScript)
- `analyzers/javascript/trace.py`: `trace(repo_root)` returns the graph with Express, Next.js and React entry points.
- `engines/typescript.py`: TypeScript language service, pinned 5.9.3, downloaded once and checked by sha512. Needs Node.js.
- The repository's own compiler and tsconfig `plugins` are never loaded, and nothing outside the copied sources is read.
  No `npm install` is needed or run.
- A call on a value of type `any` is `uncertain`. Calls through a parameter (`callback()`) are not linked.
