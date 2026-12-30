"""Kotlin (Android) rules: one table, code that must be reported next to similar code that must not (#132)"""
import unittest

from procodewave.analyzers.kotlin_android.project import Project
from procodewave.analyzers.kotlin_android.rules import run_rules
from procodewave.analyzers.kotlin_android.mainthread import blocking_chains
from procodewave.core.callgraph import Call, CallGraph, Function
from procodewave.analyzers.kotlin_android.entry_points import find_entry_points

MANIFEST = '''<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>
<activity android:name=".Open" android:exported="true"/>
<activity android:name=".Closed" android:exported="false"/>
<activity android:name=".Guarded" android:exported="true" android:permission="x.PERMISSION"/>
</application></manifest>'''

# (rule, code that must be reported, similar correct code)
SAMPLES = [
    ('unscoped-coroutine',
     'class Main : AppCompatActivity() { override fun onCreate() { GlobalScope.launch { flow.collect { show(it) } } } }',
     'class Main : AppCompatActivity() { override fun onCreate() { CoroutineScope(Dispatchers.IO).launch { save() } } }'),
    ('unscoped-coroutine',
     'class Sheet : Fragment() { fun go() { CoroutineScope(Dispatchers.IO).launch { save()\n requireView().show() } } }',
     'class Sheet : Fragment() { fun go() { viewLifecycleOwner.lifecycleScope.launch { save()\n requireView().show() } } }'),
    ('unscoped-coroutine',
     'fun show() { LaunchedEffect(Unit) { CoroutineScope(Dispatchers.IO).launch { load() } } }',
     'class Repository { fun sync() { GlobalScope.launch { load() } } }'),
    ('unscoped-coroutine',
     '@Composable\nfun Screen() { CoroutineScope(Dispatchers.IO).launch { load() } }',
     '@Composable\nfun Screen() { Button(onClick = { CoroutineScope(Dispatchers.IO).launch { send() } }) }'),
    ('webview-file-url-access',
     'fun setUp(web: WebView) { web.settings.allowUniversalAccessFromFileURLs = true }',
     'fun setUp(web: WebView) { web.settings.allowUniversalAccessFromFileURLs = false }'),
    ('webview-ignores-ssl-errors',
     'class C : WebViewClient() { override fun onReceivedSslError(v: WebView, h: SslErrorHandler, e: SslError) { h.proceed() } }',
     'class C : WebViewClient() { override fun onReceivedSslError(v: WebView, h: SslErrorHandler, e: SslError) { h.cancel() } }'),
    ('run-blocking-on-main-thread',
     'class Main : Activity() { override fun onCreate() { val user = runBlocking { dao.user() } } }',
     'class Main : Activity() { override fun onCreate() { thread { runBlocking { dao.user() } } } }'),
    ('context-leak',
     'object Holder { var context: Context? = null\n fun attach(c: Context) { context = c }\n }\n'
     'class Main : Activity() { fun go() { Holder.attach(this) } }',
     'object Holder { var context: Context? = null\n fun attach(c: Context) { context = c.applicationContext }\n }\n'
     'class Main : Activity() { fun go() { Holder.attach(this) } }'),
    ('context-leak',
     'object Holder { var activity: Activity? = null }\nclass Main : Activity() { fun go() { Holder.activity = this } }',
     'object Holder { var activity: Activity? = null\n fun clear() { activity = null } }\n'
     'class Main : Activity() { fun go() { Holder.activity = this } }'),
    ('exported-intent-redirection',
     'class Open : Activity() { fun go() { val next = intent.getParcelableExtra<Intent>("n")\n startActivity(next) } }',
     'class Closed : Activity() { fun go() { val next = intent.getParcelableExtra<Intent>("n")\n startActivity(next) } }'),
    ('exported-url-to-webview',
     'class Open : Activity() { fun go() { val url = intent.getStringExtra("u")\n web.loadUrl(url) } }',
     'class Open : Activity() { fun go() { val url = intent.getStringExtra("u")\n'
     ' if (url.startsWith("https://example.org/")) web.loadUrl(url) } }'),
]


def reported(code: str) -> list:
    project = Project({'app/Sample.kt': code}, {'app/src/main/AndroidManifest.xml': MANIFEST})
    return [hit.rule_id.split('.', 1)[1] for hit in run_rules(project, ['app/Sample.kt'])]


class KotlinAndroidTest(unittest.TestCase):
    def test_rules_report_the_mistake_and_not_the_correct_code(self):
        for rule, wrong, right in SAMPLES:
            with self.subTest(rule=rule, code=wrong):
                self.assertIn(rule, reported(wrong))
            with self.subTest(rule=rule, code=right):
                self.assertEqual(reported(right), [])

    def test_blocking_call_reached_from_a_screen_through_other_files(self):
        screen = 'class Main : Activity() {\n override fun onCreate() {\n  repository.load()\n }\n}\n'
        moved = 'class Main : Activity() {\n override fun onCreate() {\n  executor.execute { repository.load() }\n }\n}\n'
        store = 'class Repository {\n fun load() {\n  client.newCall(request).execute()\n }\n}\n'
        for code, expected in ((screen, 1), (moved, 0)):
            project = Project({'Main.kt': code, 'Repository.kt': store}, {})
            graph = CallGraph('test', 'kotlin', {
                'main': Function('main', 'onCreate', 'Main.kt', 2, 4, 'Main'),
                'load': Function('load', 'load', 'Repository.kt', 2, 4, 'Repository')},
                [Call('main', 'load', 'Main.kt', 3)])
            self.assertEqual(len(blocking_chains(graph, project)), expected, code)

    def test_entry_points_of_a_call_graph(self):
        code = ('class Base : AppCompatActivity()\n'
                'class Open : Base() {\n override fun onCreate() { }\n fun helper() { }\n}\n'
                '@Composable\nfun Screen() { }\n'
                'class Data {\n @Provides fun client(): Client { return Client() }\n}\n')
        project = Project({'a.kt': code}, {'AndroidManifest.xml': MANIFEST})
        lines = {'onCreate': 3, 'helper': 4, 'Screen': 6, 'client': 9}
        graph = CallGraph('test', 'kotlin', {n: Function(n, n, 'a.kt', line, line + 1) for n, line in lines.items()})
        entries = {e.function: (e.kind, e.label) for e in find_entry_points(graph, project)}
        self.assertEqual(entries, {'onCreate': ('activity', 'Open.onCreate (exported activity)'),
                                   'Screen': ('composable', 'Screen'), 'client': ('hilt', 'Data.client')})


if __name__ == '__main__':
    unittest.main()
