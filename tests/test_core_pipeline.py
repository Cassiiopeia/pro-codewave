import subprocess
import tempfile
import unittest
from unittest import mock

from procodewave.analyzers.javascript.rules import select
from procodewave.analyzers.c_cpp import ownership
from procodewave.analyzers.c_cpp.source import Source as CSource
from procodewave.analyzers.kotlin_android.mainthread import blocking_chains
from procodewave.analyzers.kotlin_android.project import Project
from procodewave.analyzers.kotlin_android.rules import run_rules
from procodewave.core.callgraph import Call, CallGraph, EntryPoint, Function, RawCall, link_calls
from pathlib import Path

from procodewave.analyzers.versions import load_catalog
from procodewave.core import pipeline
from procodewave.engines import installer, joern, roslyn, test_folders, typescript
from procodewave.engines.csharp_projects import ProjectMap
from procodewave.engines.typescript_project import describe_project


def _git(root, *a):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=t", *a],
                   check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.root = Path(self.d.name)
        _git(self.root, "init", "-q", "-b", "main")
        (self.root / "README.txt").write_text("hi\n")
        _git(self.root, "add", "."); _git(self.root, "commit", "-qm", "init")
        _git(self.root, "checkout", "-qb", "feature")

    def tearDown(self):
        self.d.cleanup()

    def commit_file(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        _git(self.root, "add", "."); _git(self.root, "commit", "-qm", "c " + rel)


class PipelineTests(Repo):
    def test_generic_secret_found_with_line_and_masked_evidence(self):
        self.commit_file("app/conf.py", 'import os\n\npassword = "hunter2hunter2"\n')  # pro-codewave:ignore
        res = pipeline.run_review(self.root, None)
        hits = [f for f in res.findings if f.rule_id == "generic.hardcoded-secret"]
        self.assertEqual(len(hits), 1)
        self.assertEqual((hits[0].file, hits[0].line, hits[0].severity, hits[0].category),
                         ("app/conf.py", 3, "high", "security"))
        self.assertNotIn("hunter2hunter2", hits[0].evidence)
        self.assertEqual(res.profile_name, "python")
        self.assertEqual(res.changed_files, ["app/conf.py"])
        self.assertNotIn("hunter2hunter2", res.report_md)
        self.assertIn("**1. ", res.report_md)
        self.assertEqual(res.count("high"), 1)
        self.assertEqual(res.count("critical"), 0)

    def test_version_rules_report_the_broken_sample_and_not_the_correct_one(self):
        for index, rule in enumerate(load_catalog()):
            for kind, expected in (("catches", 1), ("allows", 0)):
                with self.subTest(rule=rule["id"], kind=kind):
                    for rel, text in rule["samples"][kind].items():
                        self.commit_file(f"{index}-{kind}/{rel}", text)
                    res = pipeline.run_review(self.root, "HEAD~" + str(len(rule["samples"][kind])))
                    hits = [f for f in res.findings if f.rule_id == "version." + rule["id"]]
                    self.assertEqual(len(hits), expected)
                    if hits:
                        self.assertIn(rule["url"], hits[0].message)
        rule = next(r for r in load_catalog() if r["id"] == "pyyaml.load-without-loader")
        with self.subTest("form feed and line separator characters do not shift the line"):
            samples = rule["samples"]["catches"]
            for rel, text in samples.items():
                self.commit_file(f"form-feed/{rel}", "\x0c\n# a\u2028b\n" + text if rel.endswith(".py") else text)
            res = pipeline.run_review(self.root, "HEAD~" + str(len(samples)))
            hit, = [f for f in res.findings if f.rule_id == "version." + rule["id"]]
            written = (self.root / hit.file).read_bytes().decode("utf-8").split("\n")
            self.assertIn("yaml.load", written[hit.line - 1])


class CallGraphLinking(unittest.TestCase):
    def test_only_resolved_calls_are_evidence(self):
        def function(name, owner, line):
            return Function(owner + '.' + name, name, 'a.py', line, line + 4, owner)

        functions = {f.id: f for f in (function('run', 'Base', 1), function('run', 'Child', 10),
                                       function('get', 'Jar', 20), function('main', '', 30))}
        raw = [RawCall('.main', 'run', 'a.py', 31, ['Base.run', 'Child.run'], 'Base'),  # overrides
               RawCall('.main', 'get', 'a.py', 32, ['Jar.get'], ''),                    # could be a dict
               RawCall('.main', 'x', 'a.py', 33, ['Jar.get', 'Base.run'], 'object'),    # unrelated
               RawCall('.main', 'main', 'a.py', 30, ['.main'])]                         # the definition line
        calls = link_calls(raw, functions, {'Child': ['Base']})
        graph = CallGraph('test', 'python', functions, calls, [EntryPoint('.main', 'cli')])

        self.assertEqual(['Base.run', 'Child.run'], [c.callee for c in calls if c.certainty == 'one_of'])
        sibling = {'a': Function('a', 'run', 'a.py', 1, 2, 'A', 'app_a'), 'b': Function('b', 'run', 'b.py', 1, 2, 'B', 'app_b'),
                   'm': Function('m', 'main', 'a.py', 5, 6, '', 'app_a')}
        linked = link_calls([RawCall('m', 'run', 'a.py', 5, ['a', 'b'], 'Base', True)], sibling, depends={'app_a': ['core']})
        self.assertEqual([('a', 'certain')], [(c.callee, c.certainty) for c in linked])
        # a unit above both wires them together (dependency injection): neither depends on the other
        wired = link_calls([RawCall('m', 'run', 'a.py', 5, ['b'], 'Base')], sibling, depends={'host': ['app_a', 'app_b']})
        self.assertEqual(['b'], [c.callee for c in wired])
        # one reference that needs evaluating: no project links are trusted, so nothing is dropped
        with tempfile.TemporaryDirectory() as folder:
            host = Path(folder, 'Host.csproj')
            host.write_text('<Project><ItemGroup><ProjectReference Include="$(Root)/Impl.csproj"/></ItemGroup></Project>')
            self.assertEqual({}, ProjectMap.read(Path(folder)).depends)
            host.write_text('<Project/>')
            self.assertEqual({'Host.csproj': []}, ProjectMap.read(Path(folder)).depends)
            Path(folder, 'Directory.Build.props').write_text(
                '<Project><ItemGroup><ProjectReference Include="Impl.csproj"/></ItemGroup></Project>')
            self.assertEqual({}, ProjectMap.read(Path(folder)).depends)
        self.assertEqual([], graph.callers_of('Jar.get'))
        self.assertEqual(3, len(graph.uncertain_callers_of('Jar.get')) + len(graph.uncertain_callers_of('Base.run')))
        self.assertEqual(['.main'], [e.function for e in graph.entry_points_reaching('Child.run')])
        self.assertEqual(['Base.run'], [f.id for f in graph.functions_at('a.py', [3])])
        self.assertEqual(graph, CallGraph.from_dict(graph.to_dict()))


class EngineDownload(unittest.TestCase):
    def test_archive_is_found_by_pattern_not_by_name(self):
        names = ['joern-cli_4.9_darwin_aarch64.zip', 'joern-cli-windows-x86_64.zip', 'joern-cli-linux-x86_64.zip.sha512']
        self.assertEqual(names[0], installer.pick_asset(names, ('joern', 'cli'), 'macos', 'arm64'))
        self.assertIsNone(installer.pick_asset(names, ('joern', 'cli'), 'linux', 'x86_64'))


class JoernExport(unittest.TestCase):
    def test_records_load_and_links_are_not_staged(self):
        rows = [['F', 'a.run', 'run', 'a.py', '1', '3', ''], ['F', 'a.helper', 'helper', 'a.py', '5', '6', ''],
                ['C', 'a.run', 'helper', 'a.py', '2', '-', 'a.helper'], ['C', 'a.run', 'helper', 'a.py', '3', '', 'a.helper']]
        graph = joern.load_export('\n'.join('\t'.join(row) for row in rows), 'python')
        self.assertEqual(['certain', 'uncertain'], [c.certainty for c in graph.calls])

        with tempfile.TemporaryDirectory() as folder:
            outside, repo, stage = Path(folder) / 'outside.py', Path(folder) / 'repo', Path(folder) / 'stage'
            repo.mkdir()
            outside.write_text('secret = 1\n', encoding='utf-8')
            (repo / 'a.py').write_text('x = 1\n', encoding='utf-8')
            try:
                (repo / 'link.py').symlink_to(outside)
            except OSError:
                self.skipTest('symbolic links are not available')
            self.assertEqual(1, joern._stage(repo, stage, ('.py',)))


class TypeScriptInput(unittest.TestCase):
    def test_line_separators_and_wrong_manifest_types_do_not_stop_the_trace(self):
        graph, entries = typescript.load_export(
            '{"record":"entry","function":"a.js:1","kind":"http-route","label":"GET /a\u2028b"}\n', {}, {})
        self.assertEqual(entries[0]['label'], 'GET /a\u2028b')
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'package.json').write_text('{"dependencies": 5, "workspaces": [""]}', encoding='utf-8')
            self.assertEqual(describe_project(Path(folder))['frameworks'], {})


class JavaScriptRules(unittest.TestCase):
    def test_reports_changed_lines_outside_tests_and_keeps_the_html_rule_off(self):
        fact = {'file': 'a.ts', 'line': 3, 'target_file': 'b.ts', 'target_line': 9, 'name': 'save'}
        facts = [dict(fact, kind='async-result-tested'), dict(fact, kind='html-from-request'),
                 dict(fact, kind='async-result-tested', file='a.test.ts')]
        self.assertEqual([hit['at'] for hit in select(facts, {'a.ts': {3}, 'a.test.ts': {3}}, {})], [('a.ts', 3)])
        # the called function changed, not the call: still reported, on the changed line
        self.assertEqual(select(facts[:1], {'b.ts': {9}}, {})[0]['at'], ('b.ts', 9))
        self.assertEqual(select(facts, {'a.ts': {4}}, {'html_from_request': True}), [])


# shared with .github/scripts/engine_check.py, which runs them on the real engines
BLOCKING_REPOSITORY = 'class Repository {\n fun load() {\n  client.newCall(request).execute()\n }\n}\n'
BLOCKING_SCREEN = 'class Main : Activity() {\n override fun onCreate() {\n  %s\n }\n}\n'
FREEING_SOURCE = ('void drop(int *p) {\n    free(p);\n}\n'
                  'void use(int *a, int stop) {\n%s}\n')


class KotlinAndroidRules(unittest.TestCase):
    """The mistake is reported, code that looks like it is not (#132)"""
    ACTIVITY = 'class Main : Activity() { override fun onCreate() { %s } }'

    def rules(self, code):
        return [h.rule_id for h in run_rules(Project({'a.kt': code}, {}), ['a.kt'])]

    def test_kotlin_rules_report_only_the_mistake(self):
        with self.subTest('only what is sure'):
            for wrong, right in (
                    ('GlobalScope.launch { flow.collect { show(it) } }', 'jobs += GlobalScope.launch { flow.collect { show(it) } }'),
                    ('GlobalScope.launch { while (isActive) { poll() } }', 'GlobalScope.launch { while (true) { if (done()) break } }'),
                    ('val user = runBlocking { dao.user() }', 'handler.post { runBlocking { dao.user() } }')):
                self.assertEqual(len(self.rules(self.ACTIVITY % wrong)), 1, wrong)
                self.assertEqual(self.rules(self.ACTIVITY % right), [], right)
        with self.subTest('blocking call through another file'):
            for line, expected in (('repository.load()', 1), ('executor.execute { repository.load() }', 0),
                                   ('executor.execute(repository::load)', 0)):
                screen = BLOCKING_SCREEN % line
                graph = CallGraph('test', 'kotlin', {
                    'main': Function('main', 'onCreate', 'Main.kt', 2, 4, 'Main'),
                    'load': Function('load', 'load', 'Repository.kt', 2, 4, 'Repository')},
                    [Call('main', 'load', 'Main.kt', 3)])
                self.assertEqual(len(blocking_chains(graph, Project({'Main.kt': screen, 'Repository.kt': BLOCKING_REPOSITORY}, {}))),
                                 expected, line)


class CFamilyLinking(unittest.TestCase):
    """C and C++ adapter on parser records: no Joern needed"""

    def graph(self, files, records):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in files.items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            export = "\n".join("\t".join(str(v) for v in record) for record in records)
            return joern.load_export(export, "c", Path(folder))

    def test_c_family_links_only_what_the_source_shows(self):
        with self.subTest('platform bodies are one of'):
            graph = self.graph({"unix/lock.c": "void lock(void) {}\n", "win/lock.c": "void lock(void) {}\n",
                                "pool.c": "void work(void) { lock(); }\n"},
                               [["F", "lock", "lock", "unix/lock.c", 1, 1, ""],
                                ["F", "lock<duplicate>0", "lock", "win/lock.c", 1, 1, ""],
                                ["F", "work", "work", "pool.c", 1, 1, ""], ["C", "work", "lock", "pool.c", 1, "-", "lock"]])
            self.assertEqual(["one_of", "one_of"], [c.certainty for c in graph.calls])
        with self.subTest('member call on unknown object stays open'):
            graph = self.graph({"a.cc": "int size() { return 1; }\nint use(X x) { return x.size(); }\n"},
                               [["F", "size:int()", "size", "a.cc", 1, 1, ""], ["F", "use:int(X)", "use", "a.cc", 2, 2, ""],
                                ["C", "use:int(X)", "size", "a.cc", 2, ""]])
            self.assertEqual([], graph.calls)
        # a pointer freed by another function: the use is reported, every correct variant is silent
        for expected, body in ((1, "    drop(a);\n    a[0] = 1;\n"),
                               (0, "    drop(a);\n    a = 0;\n    a[0] = 1;\n"),
                               (0, "    if (stop)\n        drop(a);\n    else\n        a[0] = 1;\n"),
                               (0, "    if (stop) {\n        drop(a);\n        return;\n    }\n    a[0] = 1;\n"),
                               (0, "    drop(a);\n    RESET(a);\n    a[0] = 1;\n"),
                               (0, "    drop(a);\n    if (a != 0)\n        stop = 1;\n")):
            with self.subTest(body=body):
                self.assertEqual(expected, len(self.use_after_free_hits(body)))

    def use_after_free_hits(self, caller_body):
        """Source of a freeing function and its caller, with a hand-made graph"""
        text = FREEING_SOURCE % caller_body
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.c").write_text(text)
            functions = {"drop": Function("drop", "drop", "a.c", 1, 3),
                         "use": Function("use", "use", "a.c", 4, text.count("\n"))}
            line = next(n for n, t in enumerate(text.split("\n"), 1) if "drop(a)" in t)
            graph = CallGraph("hand", "c", functions, [Call("use", "drop", "a.c", line)])
            return ownership.use_after_free(ownership.Program(graph, CSource(Path(folder))))

    def test_test_folder_comes_back_as_written(self):
        staged = test_folders.staged_path("src/test/java/A.java")
        self.assertNotIn("test", staged.rpartition("/")[0])
        self.assertEqual("src/test/java/A.java", test_folders.original_paths(staged))



CSHARP_SAMPLES = {
    'App/Api.cs': '''using Microsoft.AspNetCore.Mvc;
using System.IO;
using System.Threading.Tasks;
public interface IStore { int Count(); }
public class Store : IStore { public int Count() => 1; }
public class ItemsController : ControllerBase
{
    [HttpGet("items")]
    public int Total(IStore store) => store.Count();
    public async void Fire() { await Task.Yield(); } // finds async-void
    async void Clicked(object sender, System.EventArgs e) { await Task.Yield(); }
    public string Leak(string path) { var reader = new StreamReader(path); return reader.ReadToEnd(); } // finds not-disposed
    public void Closed(string path) { var reader = new StreamReader(path); try { } finally { reader?.Dispose(); } }
    public Stream Handed(string path) { var stream = File.OpenRead(path); return stream; }
    public void Tokens() { var source = new System.Threading.CancellationTokenSource(); source.Cancel(); }
}
''',
}


@unittest.skipUnless(roslyn.find_sdk(Path(tempfile.gettempdir())), 'no .NET SDK')
class CSharpEngine(unittest.TestCase):
    def test_reports_marked_lines_only_and_links_through_the_interface(self):
        with tempfile.TemporaryDirectory() as folder:
            expected = set()
            for name, content in CSHARP_SAMPLES.items():
                (Path(folder) / name).parent.mkdir(exist_ok=True)
                (Path(folder) / name).write_text(content, encoding='utf-8')
                expected |= {(number, line.split('// finds ')[1])
                             for number, line in enumerate(content.split('\n'), 1) if '// finds ' in line}
            result = roslyn.scan(Path(folder))
            # reference packs that cannot be read are reported, not passed as clean
            sdk = roslyn.find_sdk(Path(folder))
            with mock.patch.object(roslyn, 'find_sdk', return_value=roslyn.Sdk(sdk.dotnet, sdk.version, Path(folder))):
                unreadable = roslyn.scan(Path(folder))
        self.assertIn('System.IO.StreamReader', unreadable.failure)
        self.assertEqual({(f['line'], f['rule']) for f in result.findings}, expected, result.graph.not_checked)
        self.assertEqual([e['label'] for e in result.entry_points if e['label'].startswith('GET')], ['GET /items'])
        owners = {result.graph.functions[c.callee].owner for c in result.graph.calls if c.certainty != 'uncertain'}
        self.assertEqual(owners, {'IStore', 'Store'})


if __name__ == "__main__":
    unittest.main()
