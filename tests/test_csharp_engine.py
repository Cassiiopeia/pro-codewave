"""C# samples: every line that ends with `// finds <rule>` must be reported, no other line may be.
Skipped on a machine without a .NET SDK."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from procodewave.engines.roslyn import find_sdk, scan

# file > content
SAMPLES = {
    'App/App.csproj': '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
    'App/Api.cs': '''using Microsoft.AspNetCore.Mvc;
using System.IO;
using System.Threading.Tasks;

public interface IStore { Task<int> Count(); }
public class Store : IStore
{
    public Task<int> Count() => Task.FromResult(1);
}

[ApiController]
[Route("api/[controller]")]
public class ItemsController : ControllerBase
{
    private readonly IStore _store = new Store();

    [HttpGet("count")]
    public async Task<int> Total()
    {
        await Task.Yield();
        return _store.Count().Result; // finds blocking-wait
    }

    public async Task<int> AfterAwait()
    {
        var running = _store.Count();
        await Task.WhenAll(running);
        return running.Result;
    }

    public async void Fire() // finds async-void
    {
        await Task.Delay(1);
    }

    public async void Guarded()
    {
        try { await Task.Delay(1); }
        catch { }
    }

    public async Task HeldByThread(System.Threading.Mutex mutex)
    {
        mutex.WaitOne();
        _store.Count().Wait();
        mutex.ReleaseMutex();
        await Task.Yield();
    }

    public async Task<int> Finished()
    {
        var first = await Task.WhenAny(_store.Count(), _store.Count());
        return first.Result;
    }

    public async void Clicked(object sender, System.EventArgs e) { await Task.Delay(1); }

    public string Leak(string path)
    {
        var reader = new StreamReader(path); // finds not-disposed
        return reader.ReadToEnd();
    }

    public string Closed(string path)
    {
        using var reader = new StreamReader(path);
        var kept = new StreamReader(path);
        kept.Dispose();
        var wrapped = new StreamReader(path);
        using (wrapped) { }
        return reader.ReadToEnd();
    }

    public System.Threading.Tasks.Task<string> Lazy(string path)
    {
        var reader = new StreamReader(path);
        return reader.ReadToEndAsync();
    }

    public async Task<int> Stored(Task<int> running)
    {
        await Task.Yield();
        return running.Result;
    }

    public Stream Part(string path)
    {
        var reader = new StreamReader(path);
        Stream inner = reader.BaseStream;
        return inner;
    }

    public void Domain() { var entry = new Entry(); }

    public StreamReader Handed(string path)
    {
        var reader = new StreamReader(path);
        return reader;
    }

    public void Query(FakeCommand command, string name, int id)
    {
        command.CommandText = "SELECT * FROM users WHERE name = '" + name + "'"; // finds sql-from-string
        command.CommandText = $"SELECT * FROM users WHERE id = {id}";
        command.CommandText = $"SELECT * FROM \\"{name}\\"";
        const string table = "users";
        command.CommandText = $"DELETE FROM {table} WHERE name = @name";
    }
}

public class Entry : System.IDisposable { public void Dispose() { } }
public class Base { public virtual void Close() { } }
public class Derived : Base
{
    public override void Close() { base.Close(); }
    public int Size => Lookup.Find(1);
    public void Release(System.IDisposable other) { other.Dispose(); }
}
public class FakeCommand { public string CommandText { get; set; } }
''',
    'App/Program.cs': '''var app = WebApplication.Create(args);
var items = app.MapGroup("items");
items.MapGet("{id}", (int id) => Lookup.Find(id));
app.Run();

public static class Lookup { public static int Find(int id) => id; }
''',
    'App/Window.cs': '''using System.Threading.Tasks;
public class Window
{
    async void Command() { await Task.Yield(); }
    async void Save() { await Task.Yield(); } // finds async-void
    public void Menu() { Command(); }
    public async Task Close() { Save(); await Task.Yield(); }
    public void Port()
    {
        var listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, 0);
        listener.Start();
        listener.Stop();
    }
}
''',
    'Game/Player.cs': '''public class Player : UnityEngine.MonoBehaviour
{
    void Update() { Move(); }
    void Move() { }
    async void Start() { await System.Threading.Tasks.Task.Yield(); }
}
''',
}


@unittest.skipUnless(find_sdk(Path(tempfile.gettempdir())), 'no .NET SDK')
class CSharpEngineTest(unittest.TestCase):
    def test_samples(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        expected = set()
        for name, content in SAMPLES.items():
            (folder / name).parent.mkdir(exist_ok=True)
            (folder / name).write_text(content, encoding='utf-8')
            expected |= {(name, number, line.split('// finds ')[1])
                         for number, line in enumerate(content.split('\n'), 1) if '// finds ' in line}
        result = scan(folder)
        self.assertEqual({(f['file'], f['line'], f['rule']) for f in result.findings}, expected,
                         result.graph.not_checked)
        labels = {(e['kind'], e['label']) for e in result.entry_points}
        for label in ('GET /api/Items/count', 'GET /items/{id}', 'Player.Update'):
            self.assertIn(label, {text for _, text in labels}, labels)
        functions = result.graph.functions
        names = {(functions[c.caller].name, functions[c.callee].name)
                 for c in result.graph.calls if c.certainty != 'uncertain'}
        self.assertIn(('Update', 'Move'), names)
        self.assertIn(('GET /items/{id}', 'Find'), names)
        # a call through an interface reaches its implementation
        self.assertIn(('Total', 'Count'), names)
        self.assertIn(('Size', 'Find'), names)
        # base.X() reaches the base only, and a framework interface call reaches nothing in particular
        self.assertNotIn(('Release', 'Dispose'), names)
        self.assertEqual([functions[c.callee].owner for c in result.graph.calls
                          if functions[c.caller].owner == 'Derived' and functions[c.callee].name == 'Close'], ['Base'])


if __name__ == '__main__':
    unittest.main()
