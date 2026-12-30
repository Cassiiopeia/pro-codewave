using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

record EntryPoint(string function, string kind, string label);

// Where a request or the game engine enters the code: controllers, minimal API, Unity messages
sealed class EntryPoints
{
    static readonly Dictionary<string, string> MapVerbs = new()
    {
        ["MapGet"] = "GET", ["MapPost"] = "POST", ["MapPut"] = "PUT", ["MapDelete"] = "DELETE", ["MapPatch"] = "PATCH",
    };
    static readonly HashSet<string> UnityMessages = new()
    {
        "Awake", "Start", "Update", "FixedUpdate", "LateUpdate", "OnEnable", "OnDisable", "OnDestroy", "OnGUI", "OnValidate",
        "Reset", "OnTriggerEnter", "OnTriggerStay", "OnTriggerExit", "OnCollisionEnter", "OnCollisionStay", "OnCollisionExit",
        "OnTriggerEnter2D", "OnTriggerStay2D", "OnTriggerExit2D", "OnCollisionEnter2D", "OnCollisionStay2D", "OnCollisionExit2D",
        "OnMouseDown", "OnMouseUp", "OnMouseEnter", "OnMouseExit", "OnApplicationPause", "OnApplicationFocus",
        "OnApplicationQuit", "OnBecameVisible", "OnBecameInvisible", "OnDrawGizmos", "OnDrawGizmosSelected", "OnAnimatorMove",
    };

    readonly Functions functions;
    public readonly List<EntryPoint> All = new();

    public EntryPoints(Functions functions) => this.functions = functions;

    static string MethodName(InvocationExpressionSyntax call) => (call.Expression as MemberAccessExpressionSyntax)?.Name.Identifier.Text;

    static string Text(ExpressionSyntax expression) => (expression as LiteralExpressionSyntax)?.Token.ValueText;

    static bool IsRoute(InvocationExpressionSyntax call) => MethodName(call) is { } name && MapVerbs.ContainsKey(name)
        && call.ArgumentList.Arguments.Count >= 2 && Text(call.ArgumentList.Arguments[0].Expression) != null;

    // "GET /prefix/path", with the MapGroup prefixes of the object it is called on
    static string RouteLabel(InvocationExpressionSyntax call) =>
        $"{MapVerbs[MethodName(call)]} {Join(GroupPrefix(((MemberAccessExpressionSyntax)call.Expression).Expression, 0), Text(call.ArgumentList.Arguments[0].Expression))}";

    static string Join(string prefix, string path) => "/" + string.Join("/", new[] { prefix, path }
        .Select(p => p?.Trim('/')).Where(p => !string.IsNullOrEmpty(p)));

    // app.MapGroup("a").WithTags(..) or a local variable holding it > "a"
    static string GroupPrefix(ExpressionSyntax target, int depth)
    {
        if (depth > 5) return "";
        if (target is InvocationExpressionSyntax call && call.Expression is MemberAccessExpressionSyntax access)
        {
            var inner = GroupPrefix(access.Expression, depth + 1);
            return access.Name.Identifier.Text == "MapGroup" && call.ArgumentList.Arguments.Count == 1
                ? Join(inner, Text(call.ArgumentList.Arguments[0].Expression)) : inner;
        }
        if (target is not IdentifierNameSyntax local) return "";
        var scope = target.Ancestors().FirstOrDefault(a => Functions.IsDeclaration(a) || a is CompilationUnitSyntax);
        var declared = scope?.DescendantNodes().OfType<VariableDeclaratorSyntax>()
            .FirstOrDefault(v => v.Identifier.Text == local.Identifier.Text);
        return declared?.Initializer == null ? "" : GroupPrefix(declared.Initializer.Value, depth + 1);
    }

    public static IEnumerable<(SyntaxNode, string)> RouteLambdas(SyntaxNode root) =>
        root.DescendantNodes().OfType<InvocationExpressionSyntax>().Where(IsRoute)
            .Where(c => c.ArgumentList.Arguments[1].Expression is LambdaExpressionSyntax)
            .Select(c => ((SyntaxNode)c.ArgumentList.Arguments[1].Expression, RouteLabel(c)));

    public void Read(SemanticModel model, SyntaxTree tree)
    {
        var root = tree.GetRoot();
        foreach (var call in root.DescendantNodes().OfType<InvocationExpressionSyntax>().Where(IsRoute))
        {
            var handler = call.ArgumentList.Arguments[1].Expression;
            if (functions.ByNode.TryGetValue(handler, out var lambda))
                All.Add(new EntryPoint(lambda.id, "http-route", RouteLabel(call)));
            else if (model.GetSymbolInfo(handler) is var info
                     && (info.Symbol ?? (info.CandidateSymbols.Length == 1 ? info.CandidateSymbols[0] : null)) is IMethodSymbol method
                     && functions.IdBySymbol.TryGetValue(method.OriginalDefinition, out var id))
                All.Add(new EntryPoint(id, "http-route", RouteLabel(call)));
        }
        foreach (var method in root.DescendantNodes().OfType<MethodDeclarationSyntax>())
            if (model.GetDeclaredSymbol(method) is { } symbol && functions.ByNode.TryGetValue(method, out var function))
                Method(symbol, function);
    }

    void Method(IMethodSymbol method, Function function)
    {
        var type = method.ContainingType;
        if (IsController(type) && method.DeclaredAccessibility == Accessibility.Public && !method.IsStatic && !method.IsAbstract
            && !Has(method, "NonActionAttribute", "NonAction"))
            All.Add(new EntryPoint(function.id, "http-route", ControllerRoute(type, method)));
        else if (UnityMessages.Contains(method.Name) && !method.IsStatic && IsUnityObject(type))
            All.Add(new EntryPoint(function.id, "unity-message", $"{type.Name}.{method.Name}"));
    }

    static bool Has(ISymbol symbol, params string[] names) =>
        symbol.GetAttributes().Any(a => names.Contains(a.AttributeClass?.Name));

    static IEnumerable<INamedTypeSymbol> Bases(INamedTypeSymbol type)
    {
        for (var current = type?.BaseType; current != null; current = current.BaseType) yield return current;
    }

    public static bool IsController(INamedTypeSymbol type) => type is { TypeKind: TypeKind.Class, IsAbstract: false }
        && (Bases(type).Any(b => b.Name is "ControllerBase" or "Controller") || Has(type, "ApiControllerAttribute", "ApiController"));

    // MonoBehaviour is not among the references: matched by name at the end of the chain
    public static bool IsUnityObject(INamedTypeSymbol type) => Bases(type).Any(b => b.Name is "MonoBehaviour" or "ScriptableObject");

    static string Template(ISymbol symbol, string attribute) => symbol.GetAttributes()
        .Where(a => a.AttributeClass?.Name == attribute || a.AttributeClass?.Name == attribute + "Attribute")
        .Select(a => a.ConstructorArguments.FirstOrDefault().Value as string ?? "").FirstOrDefault();

    static string ControllerRoute(INamedTypeSymbol type, IMethodSymbol method)
    {
        var verb = new[] { "Get", "Post", "Put", "Delete", "Patch" }.FirstOrDefault(v => Template(method, "Http" + v) != null);
        var prefix = new[] { type }.Concat(Bases(type)).Select(t => Template(t, "Route")).FirstOrDefault(t => t != null);
        var path = (verb == null ? null : Template(method, "Http" + verb)) is { Length: > 0 } own ? own : Template(method, "Route");
        var route = path != null && (path.StartsWith('/') || path.StartsWith('~')) ? path.TrimStart('~') : Join(prefix, path);
        var name = type.Name.EndsWith("Controller") ? type.Name[..^10] : type.Name;
        route = route.Replace("[controller]", name).Replace("[action]", method.Name);
        return $"{verb?.ToUpperInvariant() ?? "ANY"} {(route is "/" or "" ? $"{name}.{method.Name}" : route)}";
    }
}
