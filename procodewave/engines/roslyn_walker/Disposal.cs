using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

sealed partial class Rules
{
    // disposing these changes nothing, or disposing per use is the mistake
    static readonly HashSet<string> DisposalNotNeeded = new()
    {
        "MemoryStream", "StringWriter", "StringReader", "Task", "DataTable", "DataSet", "DataView", "HttpClient",
        "HttpRequestMessage", "HttpResponseMessage", "Timer",
        "CancellationTokenSource", "SemaphoreSlim", "StringContent", "ByteArrayContent", "FormUrlEncodedContent",
    };
    static readonly HashSet<string> FileFactories = new() { "Open", "OpenRead", "OpenWrite", "OpenText", "Create", "CreateText", "AppendText" };

    // using-less local that owns a disposable and never hands it on
    void UndisposedLocal(SemanticModel model, VariableDeclaratorSyntax variable)
    {
        if (variable.Initializer == null || variable.Parent?.Parent is not LocalDeclarationStatementSyntax declaration) return;
        if (!declaration.UsingKeyword.IsKind(SyntaxKind.None)) return;
        // what a program's entry creates ends with the process
        if (declaration.Parent is GlobalStatementSyntax || declaration.FirstAncestorOrSelf<MethodDeclarationSyntax>()
                is { Identifier.Text: "Main" } main && main.Modifiers.Any(SyntaxKind.StaticKeyword)) return;
        if (model.GetDeclaredSymbol(variable) is not ILocalSymbol local) return;
        var value = variable.Initializer.Value;
        var created = value is BaseObjectCreationExpressionSyntax ? model.GetTypeInfo(value).Type : OpenedFile(model, value);
        if (created is not INamedTypeSymbol type || type.TypeKind == TypeKind.Error || DisposalNotNeeded.Contains(type.Name)) return;
        // framework types only: a class of the repository may implement IDisposable without holding anything
        if (type.DeclaringSyntaxReferences.Length > 0) return;
        // a base class outside the sources (UI forms) may hand ownership to the framework
        for (var parent = type.BaseType; parent != null; parent = parent.BaseType)
            if (parent.TypeKind == TypeKind.Error) return;
        if (!type.AllInterfaces.Any(i => i.Name is "IDisposable" or "IAsyncDisposable")) return;
        // a disposable handed to the constructor may be owned by whoever handed it over
        if (value is BaseObjectCreationExpressionSyntax { ArgumentList: { } list }
            && list.Arguments.Any(a => model.GetTypeInfo(a.Expression).Type?.AllInterfaces.Any(i => i.Name == "IDisposable") == true)) return;
        var scope = declaration.Parent;
        foreach (var use in scope.DescendantNodes().OfType<IdentifierNameSyntax>().Where(i => i.Identifier.Text == local.Name))
            if (SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(use).Symbol, local) && LeavesOrIsDisposed(model, use, type.Name.EndsWith("Listener")))
                return;
        Report("not-disposed", variable, $"{type.Name} {local.Name}");
    }

    static ITypeSymbol OpenedFile(SemanticModel model, ExpressionSyntax value) =>
        value is InvocationExpressionSyntax call && model.GetSymbolInfo(call).Symbol is IMethodSymbol method
        && method.ContainingType.ToDisplayString() == "System.IO.File" && FileFactories.Contains(method.Name)
            ? method.ReturnType : null;

    // member access other than Dispose/Close keeps ownership here; anything else moves it
    // a task, a lazy sequence or an unknown type may still read from the object
    static bool IsStillRunning(ITypeSymbol type) => type == null || type.TypeKind is TypeKind.Error or TypeKind.Interface
        || type.Name is "Task" or "ValueTask";

    static bool LeavesOrIsDisposed(SemanticModel model, IdentifierNameSyntax use, bool isListener)
    {
        if (use.Ancestors().Any(a => a is AnonymousFunctionExpressionSyntax or LocalFunctionStatementSyntax)) return true;
        // using (x), await using (x.ConfigureAwait(false))
        if (use.Ancestors().OfType<UsingStatementSyntax>().Any(u => u.Expression?.Span.Contains(use.Span) == true)) return true;
        // the object shows itself, or what is returned still depends on it
        if (use.Parent is MemberAccessExpressionSyntax { Parent: InvocationExpressionSyntax invocation } called && called.Expression == use
            && (called.Name.Identifier.Text.Contains("Show")
                || use.Ancestors().Any(a => a is ReturnStatementSyntax or ArrowExpressionClauseSyntax)
                && IsStillRunning(model.GetTypeInfo(invocation).Type))) return true;
        // reader.BaseStream and the like: a disposable part goes elsewhere
        if (use.Parent is MemberAccessExpressionSyntax part && part.Expression == use
            && model.GetTypeInfo(part).Type?.AllInterfaces.Any(i => i.Name == "IDisposable") == true
            && part.Parent is not InvocationExpressionSyntax) return true;
        // x.Exited += ...: the handler may be what closes it
        if (use.Parent is MemberAccessExpressionSyntax { Parent: AssignmentExpressionSyntax handled } && handled.IsKind(SyntaxKind.AddAssignmentExpression))
            return true;
        return use.Parent switch
        {
            MemberAccessExpressionSyntax access when access.Expression == use =>
                access.Name.Identifier.Text is "Dispose" or "DisposeAsync" or "Close" or "CloseAsync"
                || access.Name.Identifier.Text == "Stop" && isListener,
            ConditionalAccessExpressionSyntax conditional => conditional.WhenNotNull.ToString().StartsWith(".Dispose")
                                                             || conditional.WhenNotNull.ToString().StartsWith(".Close"),
            ElementAccessExpressionSyntax => false,
            BinaryExpressionSyntax binary => !binary.IsKind(SyntaxKind.EqualsExpression) && !binary.IsKind(SyntaxKind.NotEqualsExpression),
            IsPatternExpressionSyntax => false,
            _ => true,
        };
    }
}
