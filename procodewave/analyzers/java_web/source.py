"""Java/XML source parsing: enclosing method, SQL id, diff change points"""
import re
from pathlib import Path
from procodewave.core.lines import split_lines
from procodewave.git_command import git_grep, run_git
from procodewave.repository_files import read_repository_lines
from typing import Dict, List, Optional, Tuple

JAVA_CONTROL_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "try", "finally", "else",
    "new", "return", "throw", "throws", "synchronized", "assert", "super", "this",
    "case", "default", "do", "break", "continue",
}


_JAVA_METHOD_DECL_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|synchronized|abstract|native|default)\s+)+"
    r"(?:<[^>]+>\s+)?(?:[\w\.\[\]<>?,\s]+)\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\([^\)]*\)\s*(?:throws\s+[\w\.,\s]+)?\s*\{?"
)


_GENERIC_FUNC_DECL_RE = re.compile(
    r"^\s*(?:[\w\:\*\~<>]+\s+)+([a-zA-Z_~][a-zA-Z0-9_:~]*)\s*\([^\);]*\)\s*(?:const\s*)?(?:throws\s+[\w\.,\s]+)?\s*\{"
)


_CLASS_DECL_RE = re.compile(r"\b(?:class|interface|enum)\s+([a-zA-Z_][a-zA-Z0-9_]*)")


def find_enclosing_method(file_lines: List[str], line_no: int, file_path: str = "") -> str:
    if not file_lines:
        return ""
    is_cpp = file_path.endswith((".c", ".cpp", ".cc", ".h", ".hpp"))
    start_idx = min(max(0, line_no - 1), len(file_lines) - 1)
    for i in range(start_idx, -1, -1):
        stripped = file_lines[i].strip()
        if not stripped or stripped.startswith(("//", "*", "/*", "@")):
            continue
        if stripped.endswith(";") and "{" not in stripped:
            continue
        if any(op in stripped for op in ("=", "logger.", "log.", "System.out", "return ")):
            continue
        joined = stripped
        if i + 1 < len(file_lines) and "{" not in stripped and not stripped.endswith(";"):
            joined = stripped + " " + file_lines[i + 1].strip()
        if not is_cpp:
            m_java = _JAVA_METHOD_DECL_RE.match(joined)
            if m_java:
                m_name = m_java.group(1)
                if m_name not in JAVA_CONTROL_KEYWORDS and not _CLASS_DECL_RE.search(joined):
                    return m_name
        m_gen = _GENERIC_FUNC_DECL_RE.match(joined)
        if m_gen:
            m_name = m_gen.group(1).split("::")[-1].lstrip("~")
            if m_name not in JAVA_CONTROL_KEYWORDS and not _CLASS_DECL_RE.search(joined):
                return m_name
        if _CLASS_DECL_RE.search(stripped):
            break
    return ""


def get_sql_id_for_line(repo_root: Path, xml_rel: str, line_no: int, commit_hash: Optional[str]) -> str:
    lines = read_repository_lines(repo_root, xml_rel, commit_hash)
    if not lines:
        return ""
    tag_re = re.compile(r'<(?:select|insert|update|delete|statement)[^>]+id=["\']([^"\']+)["\']', re.IGNORECASE)
    for i in range(min(line_no - 1, len(lines) - 1), -1, -1):
        m = tag_re.search(lines[i])
        if m:
            return m.group(1)
        if "<sqlMap" in lines[i] or "<mapper" in lines[i]:
            break
    return ""


# Changed lines starting with these are not method bodies (comments, imports)
NON_CODE_LINE_PREFIXES = ("//", "*", "/*", "import ", "package ", "#include")
JAVA_LIKE_EXTENSIONS = (".java", ".c", ".cpp", ".cc", ".h", ".hpp")
FRONT_EXTENSIONS = (".jsp", ".js")


def _record_changed_line(changes: List[dict], seen_keys: set, repo_root: Path, current_file: str, code_str: str,
                         line_number: int, revision: Optional[str], line_cache: Dict[str, List[str]]) -> None:
    """One added or removed line > at most one change per SQL id, method or front file (XML > Java-like > JSP/JS)"""
    if current_file.endswith(".xml"):
        sql_id = get_sql_id_for_line(repo_root, current_file, line_number, revision)
        key = f"xml:{current_file}:{sql_id}"
        if sql_id and key not in seen_keys:
            seen_keys.add(key)
            changes.append({"file": current_file, "context": code_str, "method": "", "xml_id": sql_id})
    elif current_file.endswith(JAVA_LIKE_EXTENSIONS):
        if code_str and not code_str.startswith(NON_CODE_LINE_PREFIXES):
            if current_file not in line_cache:
                line_cache[current_file] = read_repository_lines(repo_root, current_file, revision)
            method_name = find_enclosing_method(line_cache[current_file], line_number, current_file)
            key = f"code:{current_file}:{method_name}"
            if method_name and method_name not in JAVA_CONTROL_KEYWORDS and key not in seen_keys:
                seen_keys.add(key)
                changes.append({"file": current_file, "context": code_str, "method": method_name, "xml_id": ""})
    elif current_file.endswith(FRONT_EXTENSIONS):
        key = f"front:{current_file}"
        if key not in seen_keys:
            seen_keys.add(key)
            changes.append({"file": current_file, "context": code_str, "method": "", "xml_id": ""})


def parse_diff_changes(repo_root: Path, diff_text: str, commit_hash: Optional[str] = None) -> List[dict]:
    changes: List[dict] = []
    current_file = None
    current_new_line = 1
    current_old_line = 1
    seen_keys: set = set()
    new_cache: Dict[str, List[str]] = {}
    old_cache: Dict[str, List[str]] = {}
    old_rev = f"{commit_hash}^1" if commit_hash else "HEAD"

    for line in split_lines(diff_text):
        if line.startswith("diff --git"):
            parts = line.split()
            current_file = parts[-1].lstrip("b/")
        elif line.startswith("@@"):
            m = re.search(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if m:
                current_old_line = int(m.group(1))
                current_new_line = int(m.group(2))
        elif line.startswith("+") and not line.startswith("+++"):
            if current_file:
                _record_changed_line(changes, seen_keys, repo_root, current_file, line[1:].strip(),
                                     current_new_line, commit_hash, new_cache)
            current_new_line += 1
        elif line.startswith("-") and not line.startswith("---"):
            if current_file:
                _record_changed_line(changes, seen_keys, repo_root, current_file, line[1:].strip(),
                                     current_old_line, old_rev, old_cache)
            current_old_line += 1
        else:
            current_new_line += 1
            current_old_line += 1
    return changes


def _git_grep_working_and_tracked(repo_root: Path, pattern: str, path_globs: List[str], commit_hash: Optional[str]) -> List[Tuple[str, str]]:
    res = git_grep(repo_root, ["-I"], pattern, commit_hash, [*path_globs, ":(exclude)**/node_modules/**"])
    hits: List[Tuple[str, str]] = []
    prefix = f"{commit_hash}:" if commit_hash else ""
    if res.returncode == 0:
        for raw_line in split_lines(res.stdout):
            line = raw_line[len(prefix):] if prefix and raw_line.startswith(prefix) else raw_line
            if ":" in line:
                f_part, content_part = line.split(":", 1)
                hits.append((f_part.strip().replace("\\", "/"), content_part))
    return hits
