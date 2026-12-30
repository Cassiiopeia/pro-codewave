using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

record Function(string id, string name, string file, int line, int end_line, string owner);

// Every method, constructor, local function, minimal API lambda and top level program
sealed class Functions
{
    public readonly List<Function> All = new();
    public readonly Dictionary<SyntaxNode, Function> ByNode = new();
    public readonly Dictionary<ISymbol, string> IdBySymbol = new(SymbolEqualityComparer.Default);
    public readonly Dictionary<string, List<string>> IdsByName = new();
    public readonly List<IMethodSymbol> Declared = new();

    public static int Line(SyntaxNode node) => node.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
    static int Line(SyntaxToken token) => token.GetLocation().GetLineSpan().StartLinePosition.Line + 1;

    public static bool IsDeclaration(SyntaxNode node) => node is BaseMethodDeclarationSyntax or LocalFunctionStatementSyntax
        or AccessorDeclarationSyntax { Body: not null } or AccessorDeclarationSyntax { ExpressionBody: not null }
        or PropertyDeclarationSyntax { ExpressionBody: not null };

    // the function a node belongs to: a declaration, a route lambda or the top level program
    public Function Around(SyntaxNode node)
    {
        foreach (var parent in node.Ancestors())
            if (ByNode.TryGetValue(parent, out var function)) return function;
        return null;
    }

    public void Read(SemanticModel model, SyntaxTree tree)
    {
        var root = (CompilationUnitSyntax)tree.GetRoot();
        foreach (var node in root.DescendantNodes().Where(IsDeclaration))
        {
            var declared = model.GetDeclaredSymbol(node);
            if ((declared as IMethodSymbol ?? (declared as IPropertySymbol)?.GetMethod) is not { } symbol) continue;
            var name = symbol.MethodKind == MethodKind.Constructor ? symbol.ContainingType.Name
                : ((ISymbol)symbol.AssociatedSymbol ?? symbol).Name.Split('.').Last();
            var line = node switch
            {
                MethodDeclarationSyntax m => Line(m.Identifier),
                ConstructorDeclarationSyntax c => Line(c.Identifier),
                LocalFunctionStatementSyntax l => Line(l.Identifier),
                PropertyDeclarationSyntax p => Line(p.Identifier),
                _ => Line(node),
            };
            var function = Add(node, name, tree.FilePath, line, symbol.ContainingType?.ToDisplayString() ?? "");
            IdBySymbol[symbol] = function.id;
            if (symbol.PartialDefinitionPart != null) IdBySymbol[symbol.PartialDefinitionPart] = function.id;
            Declared.Add(symbol);
        }
        foreach (var (lambda, label) in EntryPoints.RouteLambdas(root))
            Add(lambda, label, tree.FilePath, Line(lambda), "");
        if (root.Members.OfType<GlobalStatementSyntax>().Any())
            Add(root, "<program>", tree.FilePath, Line(root.Members.OfType<GlobalStatementSyntax>().First()), "");
    }

    Function Add(SyntaxNode node, string name, string file, int line, string owner)
    {
        var id = $"{file}:{line}:{name}:{node.SpanStart}";
        var function = new Function(id, name, file, line, node.GetLocation().GetLineSpan().EndLinePosition.Line + 1, owner);
        All.Add(function);
        ByNode[node] = function;
        if (!IdsByName.TryGetValue(name, out var same)) IdsByName[name] = same = new();
        same.Add(id);
        return function;
    }
}
