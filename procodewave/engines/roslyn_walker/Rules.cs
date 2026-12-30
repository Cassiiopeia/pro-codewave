using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

record Finding(string rule, string file, int line, string function, string name, string evidence);

// Four rules. A type or symbol that did not bind means no finding
sealed partial class Rules
{
    readonly Functions functions;
    public readonly List<Finding> All = new();

    // async void candidates, and the methods that async code calls
    readonly Dictionary<ISymbol, Finding> asyncVoids = new(SymbolEqualityComparer.Default);
    readonly HashSet<ISymbol> calledFromAsync = new(SymbolEqualityComparer.Default);

    public Rules(Functions functions) => this.functions = functions;

    // async void is a bug when a caller goes on without it, or when a server request runs it
    public void Finish() => All.AddRange(asyncVoids.Where(c => calledFromAsync.Contains(c.Key)
        || c.Key is IMethodSymbol { ContainingType: { } type } && (EntryPoints.IsController(type) || IsWebCode(c.Key))).Select(c => c.Value));

    static bool IsWebCode(ISymbol symbol) => symbol.DeclaringSyntaxReferences.Any(r =>
        r.SyntaxTree.GetCompilationUnitRoot().Usings.Any(u => u.Name?.ToString().StartsWith("Microsoft.AspNetCore") == true));

    public void Read(SemanticModel model, SyntaxTree tree)
    {
        foreach (var node in tree.GetRoot().DescendantNodes())
        {
            switch (node)
            {
                case MethodDeclarationSyntax method: AsyncVoid(model, method, method.Modifiers, method.ReturnType, method.Identifier); break;
                case LocalFunctionStatementSyntax local: AsyncVoid(model, local, local.Modifiers, local.ReturnType, local.Identifier); break;
                case MemberAccessExpressionSyntax access: BlockingWait(model, access); break;
                case VariableDeclaratorSyntax variable: UndisposedLocal(model, variable); break;
                case AssignmentExpressionSyntax assignment: SqlText(model, assignment); break;
                case InvocationExpressionSyntax call:
                    if (IsAsyncCode(call) && model.GetSymbolInfo(call).Symbol is IMethodSymbol target) calledFromAsync.Add(target.OriginalDefinition);
                    SqlCall(model, call);
                    break;
                case ObjectCreationExpressionSyntax creation: SqlCommand(model, creation); break;
            }
        }
    }

    void Report(string rule, SyntaxNode node, string name)
    {
        var tree = node.SyntaxTree;
        var line = Functions.Line(node);
        var text = tree.GetText().Lines[line - 1].ToString().Trim();
        All.Add(new Finding(rule, tree.FilePath, line, functions.Around(node)?.id ?? functions.ByNode.GetValueOrDefault(node)?.id ?? "",
            name, text.Length > 200 ? text[..200] : text));
    }

    // async void outside event handlers: the caller cannot await it and its exception ends the process
    void AsyncVoid(SemanticModel model, SyntaxNode node, SyntaxTokenList modifiers, TypeSyntax returns, SyntaxToken name)
    {
        if (!modifiers.Any(SyntaxKind.AsyncKeyword) || returns.ToString() != "void") return;
        if (model.GetDeclaredSymbol(node) is not IMethodSymbol method) return;
        // signature forced from outside
        if (method.IsOverride || ImplementsInterface(method)) return;
        // an unknown base or interface may be what forces the signature
        if (IsPartlyUnknown(method.ContainingType)) return;
        if (method.Parameters.Any(p => IsEventData(p.Type) || p.Type.Name.EndsWith("EventArgs") || p.Type.Name.EndsWith("Event")
                                       || p.Type.Name.EndsWith("EventData"))) return;
        // subscribed to an event or passed where a void delegate is expected
        var type = node.FirstAncestorOrSelf<TypeDeclarationSyntax>();
        if (type != null && type.DescendantNodes().OfType<IdentifierNameSyntax>().Any(i => i.Identifier.Text == name.Text && IsUsedAsValue(i)))
            return;
        // engine messages are called by name
        if (name.Text.StartsWith("On") || (method.ContainingType != null && EntryPoints.IsUnityObject(method.ContainingType))) return;
        // the whole body handles its own errors
        var body = (node as MethodDeclarationSyntax)?.Body ?? (node as LocalFunctionStatementSyntax)?.Body;
        if (body != null && body.Statements.LastOrDefault() is TryStatementSyntax { Catches.Count: > 0 } guarded
            && !body.Statements.Take(body.Statements.Count - 1).SelectMany(s => s.DescendantNodesAndSelf()).Any(n => n is AwaitExpressionSyntax))
            return;
        if (!(node.DescendantNodes().OfType<AwaitExpressionSyntax>().Any())) return;
        asyncVoids[method] = new Finding("async-void", node.SyntaxTree.FilePath, Functions.Line(returns),
            functions.ByNode.GetValueOrDefault(node)?.id ?? "", name.Text, $"async void {name.Text}");
    }

    static bool IsEventData(ITypeSymbol type)
    {
        for (; type != null; type = type.BaseType)
            if (type.Name == "EventArgs") return true;
        return false;
    }

    static bool IsPartlyUnknown(INamedTypeSymbol type)
    {
        if (type == null) return false;
        if (type.Interfaces.Any(i => i.TypeKind == TypeKind.Error)) return true;
        for (var parent = type.BaseType; parent != null; parent = parent.BaseType)
            if (parent.TypeKind == TypeKind.Error && !(parent.Name is "MonoBehaviour" or "ScriptableObject" or "Controller" or "ControllerBase"))
                return true;
        return false;
    }

    static bool ImplementsInterface(IMethodSymbol method) => method.ContainingType != null && method.ContainingType.AllInterfaces
        .SelectMany(i => i.GetMembers().OfType<IMethodSymbol>())
        .Any(m => SymbolEqualityComparer.Default.Equals(method.ContainingType.FindImplementationForInterfaceMember(m), method));

    static bool IsUsedAsValue(IdentifierNameSyntax identifier)
    {
        SyntaxNode node = identifier;
        if (node.Parent is MemberAccessExpressionSyntax access && access.Name == identifier) node = access;
        return node.Parent is ArgumentSyntax
               || (node.Parent is AssignmentExpressionSyntax assignment && assignment.Right == node)
               || node.Parent is EqualsValueClauseSyntax;
    }

    static bool IsTask(ITypeSymbol type) => type is { Name: "Task" or "ValueTask" }
        && type.ContainingNamespace?.ToDisplayString() == "System.Threading.Tasks";

    // .Result / .Wait() / .GetAwaiter().GetResult() on a task inside async code
    void BlockingWait(SemanticModel model, MemberAccessExpressionSyntax access)
    {
        ExpressionSyntax task = null;
        var member = access.Name.Identifier.Text;
        if (member == "Result") task = access.Expression;
        else if (member == "Wait" && access.Parent is InvocationExpressionSyntax { ArgumentList.Arguments.Count: 0 }) task = access.Expression;
        else if (member == "GetResult" && access.Expression is InvocationExpressionSyntax
                 { Expression: MemberAccessExpressionSyntax { Name.Identifier.Text: "GetAwaiter" } awaiter }) task = awaiter.Expression;
        // only a task started right here: a stored one may already be complete
        if (task is not InvocationExpressionSyntax || !IsTask(model.GetTypeInfo(task).Type)) return;
        if (!IsAsyncCode(access) || HoldsThreadLock(access)) return;
        Report("blocking-wait", access.Name, task.ToString());
    }

    // mutex and monitor belong to a thread: awaiting inside would release them from another one
    static bool HoldsThreadLock(SyntaxNode use)
    {
        if (use.Ancestors().Any(a => a is LockStatementSyntax)) return true;
        var function = use.Ancestors().FirstOrDefault(Functions.IsDeclaration);
        return function != null && function.DescendantNodes().OfType<MemberAccessExpressionSyntax>().Any(m => m.Name.Identifier.Text
            is "WaitOne" or "ReleaseMutex" or "EnterReadLock" or "EnterWriteLock" or "EnterUpgradeableReadLock"
            || m.Name.Identifier.Text == "Enter" && m.Expression.ToString().EndsWith("Monitor"));
    }

    static bool IsAsyncCode(SyntaxNode node)
    {
        foreach (var parent in node.Ancestors())
        {
            var modifiers = parent switch
            {
                MethodDeclarationSyntax m => m.Modifiers,
                LocalFunctionStatementSyntax l => l.Modifiers,
                AnonymousFunctionExpressionSyntax a => a.Modifiers,
                _ => default,
            };
            if (parent is MethodDeclarationSyntax or LocalFunctionStatementSyntax or AnonymousFunctionExpressionSyntax)
                return modifiers.Any(SyntaxKind.AsyncKeyword);
        }
        return false;
    }
}
