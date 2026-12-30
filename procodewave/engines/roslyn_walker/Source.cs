using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

// Source files > one compilation. No project file, restore or build of the reviewed code
sealed class Source
{
    static readonly string[] Symbols = { "NET", "NETCOREAPP", "NET6_0_OR_GREATER", "NET7_0_OR_GREATER", "NET8_0_OR_GREATER" };
    static readonly string[] Usings = { "System", "System.Collections.Generic", "System.IO", "System.Linq", "System.Net.Http",
        "System.Threading", "System.Threading.Tasks" };
    // implicit usings of web projects
    static readonly string[] WebUsings = { "Microsoft.AspNetCore.Builder", "Microsoft.AspNetCore.Http", "Microsoft.AspNetCore.Routing",
        "Microsoft.AspNetCore.Hosting", "Microsoft.Extensions.Configuration", "Microsoft.Extensions.DependencyInjection",
        "Microsoft.Extensions.Hosting", "Microsoft.Extensions.Logging" };

    public List<SyntaxTree> Trees;
    public CSharpCompilation Compilation;

    public static Source Load(string root, string referencePacks)
    {
        var options = new CSharpParseOptions(LanguageVersion.Preview, preprocessorSymbols: Symbols);
        var trees = Directory.EnumerateFiles(root, "*.cs", SearchOption.AllDirectories).OrderBy(p => p, StringComparer.Ordinal)
            .Select(p => CSharpSyntaxTree.ParseText(File.ReadAllText(p), options, Path.GetRelativePath(root, p).Replace('\\', '/')))
            .ToList();
        var globals = string.Concat(Usings.Concat(WebUsings).Select(n => $"global using {n};\n"));
        // netstandard declares System types a second time: every such type turns ambiguous and the rules stay silent
        var references = (Directory.Exists(referencePacks) ? Directory.GetDirectories(referencePacks, "*.Ref") : Array.Empty<string>())
            .Where(p => !Path.GetFileName(p).StartsWith("NETStandard.", StringComparison.OrdinalIgnoreCase))
            .SelectMany(LatestAssemblies)
            .Select(f => (MetadataReference)MetadataReference.CreateFromFile(f));
        return new Source
        {
            Trees = trees,
            Compilation = CSharpCompilation.Create("scan", trees.Append(CSharpSyntaxTree.ParseText(globals, options)), references,
                new CSharpCompilationOptions(OutputKind.ConsoleApplication, allowUnsafe: true)),
        };
    }

    // basic types that do not resolve: references missing or declared twice
    public List<string> Unresolved() => new[] { "System.String", "System.IDisposable", "System.IO.StreamReader" }
        .Where(name => Compilation.GetTypeByMetadataName(name) == null).ToList();

    // packs/<name>.Ref/<version>/ref/net*/ > assemblies of the newest version
    static IEnumerable<string> LatestAssemblies(string pack)
    {
        var version = Directory.GetDirectories(pack)
            .OrderBy(d => Version.TryParse(Path.GetFileName(d).Split('-')[0], out var v) ? v : new Version(0, 0)).LastOrDefault();
        var folder = version == null ? null : Path.Combine(version, "ref");
        return folder != null && Directory.Exists(folder) ? Directory.GetFiles(folder, "*.dll", SearchOption.AllDirectories)
            : Array.Empty<string>();
    }
}
