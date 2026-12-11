// Export full method -> callers mapping from a source root via Joern CPG.
// Env:
//   JOERN_INPUT   : source directory path (forward slashes)
//   JOERN_OUT     : output JSON path (forward slashes)
//   JOERN_PROJECT : Joern workspace project name

import java.nio.file.{Files, Paths}
import scala.util.Try

def jsonEscape(s: String): String = {
  if (s == null) return ""
  val sb = new StringBuilder(s.length + 8)
  var i = 0
  while (i < s.length) {
    s.charAt(i) match {
      case '"'  => sb.append("\\\"")
      case '\\' => sb.append("\\\\")
      case '\b' => sb.append("\\b")
      case '\f' => sb.append("\\f")
      case '\n' => sb.append("\\n")
      case '\r' => sb.append("\\r")
      case '\t' => sb.append("\\t")
      case c if c < ' ' => sb.append(f"\\u${c.toInt}%04x")
      case c => sb.append(c)
    }
    i += 1
  }
  sb.toString
}

@main def main(): Unit = {
  val input = sys.env.getOrElse("JOERN_INPUT", "").trim
  val out = sys.env.getOrElse("JOERN_OUT", "").trim
  val project = sys.env.getOrElse("JOERN_PROJECT", "local-repo").trim
  val lang = sys.env.getOrElse("JOERN_LANG", "java").trim.toLowerCase

  if (input.isEmpty || out.isEmpty) {
    throw new IllegalArgumentException("JOERN_INPUT and JOERN_OUT are required")
  }

  // Delete previous project workspace if present so re-indexing never fails on duplicate project name.
  Try(delete(project))

  lang match {
    case "c" | "cpp" => importCode.c(input, project)
    case _           => importCode.java(input, project)
  }

  val callerMap = scala.collection.mutable.LinkedHashMap[String, scala.collection.mutable.LinkedHashSet[String]]()

  cpg.method.isExternal(false).l.foreach { m =>
    val mName = Option(m.name).getOrElse("").trim
    if (mName.nonEmpty && !mName.startsWith("<")) {
      val callers = m.caller.isExternal(false).dedup.l
        .filter(c => c.filename != m.filename || c.name != m.name)
        .filter(c => !Option(c.name).getOrElse("").startsWith("<"))
        .take(40)
        .map { c =>
          val fname = Option(c.filename).getOrElse("").replace('\\', '/')
          val lineNo = c.lineNumber.getOrElse(0)
          if (lineNo > 0) s"$fname :: ${c.name} (line $lineNo)"
          else s"$fname :: ${c.name}"
        }
      if (callers.nonEmpty) {
        val bucket = callerMap.getOrElseUpdate(mName, scala.collection.mutable.LinkedHashSet[String]())
        callers.foreach(bucket += _)
      }
    }
  }

  val outPath = Paths.get(out)
  if (outPath.getParent != null) {
    Files.createDirectories(outPath.getParent)
  }

  val writer = new java.io.PrintWriter(out, "UTF-8")
  try {
    writer.println("{")
    writer.println(s"""  "project": "${jsonEscape(project)}",""")
    writer.println(s"""  "method_count": ${cpg.method.isExternal(false).size},""")
    writer.println(s"""  "call_count": ${cpg.call.size},""")
    writer.println("""  "callers": {""")
    val entries = callerMap.toList
    var idx = 0
    while (idx < entries.size) {
      val (mName, callers) = entries(idx)
      val arr = callers.take(60).map(c => s""""${jsonEscape(c)}"""").mkString(", ")
      val comma = if (idx + 1 < entries.size) "," else ""
      writer.println(s"""    "${jsonEscape(mName)}": [$arr]$comma""")
      idx += 1
    }
    writer.println("  }")
    writer.println("}")
  } finally {
    writer.close()
  }

  println(s"[joern] exported ${callerMap.size} methods with callers to $out")
}
