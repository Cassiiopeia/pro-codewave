using System.Text.Json;

// arguments: source folder, reference packs folder, output file
var source = Source.Load(Path.GetFullPath(args[0]), args[1]);
var functions = new Functions();
foreach (var tree in source.Trees) functions.Read(source.Compilation.GetSemanticModel(tree), tree);

var calls = new Calls(functions);
var entryPoints = new EntryPoints(functions);
var rules = new Rules(functions);
foreach (var tree in source.Trees)
{
    var model = source.Compilation.GetSemanticModel(tree);
    calls.Read(model, tree);
    entryPoints.Read(model, tree);
    rules.Read(model, tree);
}
rules.Finish();
File.WriteAllText(args[2], JsonSerializer.Serialize(new
{
    functions = functions.All,
    calls = calls.All,
    parents = calls.Parents,
    entry_points = entryPoints.All,
    findings = rules.All,
    unresolved = source.Unresolved(),
}));
