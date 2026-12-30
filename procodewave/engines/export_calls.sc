// CPG > tab separated records keyed by FULL name (never the short name)
//   F id name file line endLine owner      (definition)
//   C caller name file line receiver ids   (call; receiver: "-" none, "" unknown type)
//   P class parent                         (direct base class or interface)
import io.shiftleft.codepropertygraph.generated.nodes.{Call, Method}

@main def main(): Unit = {
  // environment, not --param: joern.bat splits an argument at "=" on Windows
  val cpgFile = sys.env("PROCODEWAVE_CPG_FILE")
  val out = sys.env("PROCODEWAVE_CALLS_FILE")
  importCpg(cpgFile)

  def clean(s: String): String = Option(s).getOrElse("").replaceAll("[\\t\\r\\n]+", " ")
  // synthetic methods of the frontends (operators, meta class adapters) are not definitions
  def isDefinition(m: Method): Boolean =
    !m.isExternal && !m.name.startsWith("<operator") && m.name != "<body>" &&
      !m.fullName.contains("<meta") && !m.fullName.contains("<fake")
  def isClassName(name: String): Boolean = name.nonEmpty && !name.startsWith("<") && !name.contains("<module>:")
  def ownerOf(m: Method): String =
    m.typeDecl.filter(t => isClassName(t.name)).fullName.headOption.getOrElse("")
  def shortName(m: Method): String =
    if (m.name == "<init>") m.typeDecl.name.headOption.getOrElse(m.name) else m.name

  // None: not a member call. "": member call on a receiver of unknown or built-in type
  def receiverOf(c: Call): Option[String] = {
    val isMember = c.name != "<init>" &&
      java.util.regex.Pattern.compile("(\\.|->|::)\\s*" + java.util.regex.Pattern.quote(c.name) + "\\b").matcher(c.code).find()
    if (!isMember) None
    else {
      val kind = c.argument.argumentIndex(0).l.headOption
        .map(a => a.propertyOption[String]("TYPE_FULL_NAME").getOrElse("")).getOrElse("")
      val isUnknown = kind.isEmpty || kind == "ANY" || kind.startsWith("<unknown") || kind.startsWith("__builtin") ||
        kind.startsWith("__ecma") || kind.contains("<returnValue>") || kind.contains("<member>")
      Some(if (isUnknown) "" else kind)
    }
  }

  val writer = new java.io.PrintWriter(out, "UTF-8")
  def record(fields: String*): Unit = writer.println(fields.map(clean).mkString("\t"))
  try {
    cpg.method.filter(isDefinition).foreach { m =>
      val line = m.lineNumber.getOrElse(0)
      record("F", m.fullName, shortName(m), m.filename, line.toString, m.lineNumberEnd.getOrElse(line).toString, ownerOf(m))
    }
    cpg.call.filterNot(_.name.startsWith("<operator")).foreach { c =>
      val targets = c.callee(NoResolve).filter(isDefinition).fullName.l.distinct
      // some calls have no enclosing method: asking their file would stop the whole export
      // C, C++: the frontend resolves no unqualified call inside a namespace; the adapter looks the name up
      val isKept = Option(c.method).exists(m => isDefinition(m) &&
        (targets.nonEmpty || m.filename.matches("(?i).*\\.(c|h|cc|cpp|cxx|hpp)")))
      if (isKept) {
        val receiver = receiverOf(c).getOrElse("-")
        record((Seq("C", c.method.fullName, c.name, c.method.filename, c.lineNumber.getOrElse(0).toString, receiver) ++ targets): _*)
      }
    }
    cpg.typeDecl.filterNot(_.isExternal).foreach { t =>
      t.inheritsFromTypeFullName.foreach(parent => record("P", t.fullName, parent))
    }
  } finally writer.close()
}
