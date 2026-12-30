using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

sealed partial class Rules
{
    static readonly Regex SqlStatement = new(
        @"\b(SELECT\b[\s\S]*\bFROM|INSERT\s+INTO|UPDATE\b[\s\S]*\bSET|DELETE\s+FROM|MERGE\s+INTO|EXEC(UTE)?\s)", RegexOptions.IgnoreCase);
    static readonly HashSet<string> RawSqlMethods = new() { "FromSqlRaw", "ExecuteSqlRaw", "ExecuteSqlRawAsync", "SqlQueryRaw" };
    static readonly Regex DapperMethods = new(@"^(Query(First|Single|Multiple)?(OrDefault)?|Execute(Scalar|Reader)?)(Async)?$");

    // command.CommandText = ...
    void SqlText(SemanticModel model, AssignmentExpressionSyntax assignment)
    {
        if (assignment.Left is MemberAccessExpressionSyntax { Name.Identifier.Text: "CommandText" }
            or IdentifierNameSyntax { Identifier.Text: "CommandText" })
            Sql(model, assignment.Right, "CommandText");
    }

    // new SqlCommand(text, ...)
    void SqlCommand(SemanticModel model, ObjectCreationExpressionSyntax creation)
    {
        var type = creation.Type.ToString().Split('.').Last();
        if (type.EndsWith("Command") && Regex.IsMatch(type, "Sql|Npgsql|Sqlite|SQLite|Oracle|OleDb|Odbc|MySql")
            && creation.ArgumentList?.Arguments.Count > 0)
            Sql(model, creation.ArgumentList.Arguments[0].Expression, type);
    }

    // EF raw SQL and Dapper style extensions
    void SqlCall(SemanticModel model, InvocationExpressionSyntax call)
    {
        if (call.Expression is not MemberAccessExpressionSyntax access || call.ArgumentList.Arguments.Count == 0) return;
        var name = access.Name.Identifier.Text;
        if (RawSqlMethods.Contains(name) || DapperMethods.IsMatch(name))
        {
            var text = call.ArgumentList.Arguments.FirstOrDefault(a => a.NameColon?.Name.Identifier.Text == "sql")
                       ?? call.ArgumentList.Arguments[0];
            Sql(model, text.Expression, name);
        }
    }

    // reported only when a string parameter of the enclosing function is glued into an SQL statement
    void Sql(SemanticModel model, ExpressionSyntax expression, string sink)
    {
        var parts = new List<ExpressionSyntax>();
        var literal = new System.Text.StringBuilder();
        var values = new HashSet<ExpressionSyntax>();
        Parts(model, expression, parts, values, literal, 0);
        if (!SqlStatement.IsMatch(literal.ToString())) return;
        // only where a value goes: table and column names cannot be parameters
        var input = parts.FirstOrDefault(p => values.Contains(p) && IsOutsideText(model, p));
        if (input != null) Report("sql-from-string", expression, $"{sink} with {input}");
    }

    // the text before a part ends like a value position: a quote, a comparison, LIKE, IN (
    static readonly Regex BeforeValue = new(@"(=|<|>|'%?|\bLIKE\s+'?%?|\bIN\s*\(|\bVALUES\s*\([^)]*)\s*$", RegexOptions.IgnoreCase);

    static void Parts(SemanticModel model, ExpressionSyntax expression, List<ExpressionSyntax> parts,
        HashSet<ExpressionSyntax> values, System.Text.StringBuilder literal, int depth)
    {
        switch (expression)
        {
            case ParenthesizedExpressionSyntax inner: Parts(model, inner.Expression, parts, values, literal, depth); break;
            case LiteralExpressionSyntax text: literal.Append(text.Token.ValueText); break;
            case BinaryExpressionSyntax add when add.IsKind(SyntaxKind.AddExpression):
                Parts(model, add.Left, parts, values, literal, depth);
                Parts(model, add.Right, parts, values, literal, depth);
                break;
            case InterpolatedStringExpressionSyntax interpolated:
                foreach (var content in interpolated.Contents)
                    if (content is InterpolatedStringTextSyntax piece) literal.Append(piece.TextToken.ValueText);
                    else Parts(model, ((InterpolationSyntax)content).Expression, parts, values, literal, depth);
                break;
            // a local assigned once: look at what it was built from
            case IdentifierNameSyntax name when depth < 2 && model.GetSymbolInfo(name).Symbol is ILocalSymbol local
                                                && local.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is VariableDeclaratorSyntax
                                                    { Initializer: { } initial }:
                Parts(model, initial.Value, parts, values, literal, depth + 1);
                break;
            default:
                parts.Add(expression);
                if (BeforeValue.IsMatch(literal.ToString().TrimEnd())) values.Add(expression);
                break;
        }
    }

    // a string that the caller of this function chose
    static bool IsOutsideText(SemanticModel model, ExpressionSyntax expression)
    {
        if (model.GetTypeInfo(expression).Type?.SpecialType != SpecialType.System_String) return false;
        var root = expression;
        while (root is MemberAccessExpressionSyntax access) root = access.Expression;
        return model.GetSymbolInfo(root).Symbol is IParameterSymbol parameter
               && parameter.ContainingSymbol is IMethodSymbol { DeclaredAccessibility: not Accessibility.Private };
    }
}
