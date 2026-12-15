"""parse_diff_changes: added and removed lines of Java, MyBatis XML and JSP/JS files become one change per method, SQL id or front file"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from procodewave.analyzers.java_web.source import parse_diff_changes

JAVA_BEFORE = (
    "public class UserService {\n"
    "    public void save() {\n"
    "        int a = 1;\n"
    "    }\n"
    "    public void remove() {\n"
    "        int b = 2;\n"
    "    }\n"
    "}\n"
)
JAVA_AFTER = JAVA_BEFORE.replace("int a = 1;", "int a = 10;\n        int c = 3;").replace("        int b = 2;\n", "")
XML_BEFORE = '<mapper>\n  <select id="findUser">\n    SELECT * FROM users\n  </select>\n</mapper>\n'
XML_AFTER = XML_BEFORE.replace("SELECT * FROM users", "SELECT id FROM users")
JS_BEFORE = "var a = 1;\n"
JS_AFTER = "var a = 2;\nvar b = 3;\n"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True).stdout


class ParseDiffChanges(unittest.TestCase):
    def test_changes_are_grouped_per_method_sql_id_and_front_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _git(root, "init", "-q")
            _git(root, "config", "user.email", "t@example.com")
            _git(root, "config", "user.name", "t")
            files = {"UserService.java": (JAVA_BEFORE, JAVA_AFTER), "UserMapper.xml": (XML_BEFORE, XML_AFTER),
                     "list.js": (JS_BEFORE, JS_AFTER)}
            for name, (before, _after) in files.items():
                (root / name).write_text(before, encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-qm", "base")
            for name, (_before, after) in files.items():
                (root / name).write_text(after, encoding="utf-8")
            changes = parse_diff_changes(root, _git(root, "diff", "-U0"))
        summary = sorted((change["file"], change["method"], change["xml_id"]) for change in changes)
        self.assertEqual([("UserMapper.xml", "", "findUser"), ("UserService.java", "remove", ""),
                          ("UserService.java", "save", ""), ("list.js", "", "")], summary)
        self.assertEqual(4, len(changes))


if __name__ == "__main__":
    unittest.main()
