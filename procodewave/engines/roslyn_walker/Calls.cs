using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

record RawCall(string caller, string name, string file, int line, List<string> candidates, string receiver, bool is_closed_set);

// Calls as the compiler binds them; certainty is judged by the core
sealed class Calls
{
    readonly Functions functions;
    // declaration > its overrides and implementations in the repository
    readonly Dictionary<ISymbol, List<string>> family = new(SymbolEqualityComparer.Default);
    public readonly List<RawCall> All = new();
    public readonly Dictionary<string, List<string>> Parents = new();

    public Calls(Functions functions)
    {
        this.functions = functions;
        foreach (var method in functions.Declared) JoinFamily(method);
        foreach (var type in functions.Declared.Select(m => m.ContainingType).Where(t => t != null)
                     .Distinct<INamedTypeSymbol>(SymbolEqualityComparer.Default))
            Parents[type.ToDisplayString()] = type.Interfaces.Append(type.BaseType).Where(t => t != null)
                .Select(t => t.OriginalDefinition.ToDisplayString()).ToList();
    }

    void JoinFamily(IMethodSymbol method)
    {
        for (var over = method.OverriddenMethod; over != null; over = over.OverriddenMethod) Join(over, method);
        var type = method.ContainingType;
        if (type == null || type.TypeKind == TypeKind.Interface) return;
        foreach (var member in type.AllInterfaces.SelectMany(i => i.GetMembers().OfType<IMethodSymbol>()))
            if (SymbolEqualityComparer.Default.Equals(type.FindImplementationForInterfaceMember(member)?.OriginalDefinition, method))
                Join(member, method);
    }

    void Join(IMethodSymbol declaration, IMethodSymbol implementation)
    {
        var key = declaration.OriginalDefinition;
        if (!family.TryGetValue(key, out var list)) family[key] = list = new();
        if (functions.IdBySymbol.TryGetValue(implementation.OriginalDefinition, out var id) && !list.Contains(id)) list.Add(id);
    }

    public void Read(SemanticModel model, SyntaxTree tree)
    {
        foreach (var node in tree.GetRoot().DescendantNodes())
        {
            if (node is not (InvocationExpressionSyntax or BaseObjectCreationExpressionSyntax)) continue;
            var caller = functions.Around(node);
            if (caller == null) continue;
            var expression = (node as InvocationExpressionSyntax)?.Expression;
            var nameNode = expression switch
            {
                MemberAccessExpressionSyntax m => m.Name,
                MemberBindingExpressionSyntax b => b.Name,
                SimpleNameSyntax s => s,
                _ => (SyntaxNode)node,
            };
            var name = nameNode is SimpleNameSyntax simple ? simple.Identifier.Text
                : (node as ObjectCreationExpressionSyntax)?.Type.ToString().Split('<')[0].Split('.').Last() ?? "";
            var isBaseCall = expression is MemberAccessExpressionSyntax { Expression: BaseExpressionSyntax };
            Resolve(model.GetSymbolInfo(node), isBaseCall, caller.id, name, tree.FilePath, Functions.Line(nameNode));
        }
    }

    void Resolve(SymbolInfo info, bool isBaseCall, string caller, string name, string file, int line)
    {
        var symbols = info.Symbol != null ? new[] { info.Symbol } : info.CandidateSymbols.ToArray();
        var candidates = new List<string>();
        string receiver = null;
        foreach (var method in symbols.OfType<IMethodSymbol>())
        {
            var target = (method.ReducedFrom ?? method).OriginalDefinition;
            if (functions.IdBySymbol.TryGetValue(target, out var id)) candidates.Add(id);
            // not for base.X(), nor for framework members (Dispose, ToString): any object may be behind those
            if (!isBaseCall && target.DeclaringSyntaxReferences.Length > 0 && family.TryGetValue(target, out var more))
                candidates.AddRange(more);
            receiver = target.ContainingType?.ToDisplayString();
            if (name == "") name = target.Name;
        }
        // nothing bound: every function of that name, with an unknown receiver (stays uncertain)
        if (symbols.Length == 0 && name != "" && functions.IdsByName.TryGetValue(name, out var same))
        {
            candidates.AddRange(same);
            receiver = "";
        }
        if (candidates.Count > 0) All.Add(new RawCall(caller, name, file, line, candidates.Distinct().ToList(), receiver, info.Symbol != null));
    }
}
