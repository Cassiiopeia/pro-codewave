"""Impact path tracing: callers, endpoints, parent view guards"""
import re
from pathlib import Path
from procodewave.core.lines import split_lines
from procodewave.git_command import git_grep, run_git
from procodewave.repository_files import find_webapp_dirs, read_repository_lines
from typing import List, Optional, Set, Tuple
from .source import JAVA_CONTROL_KEYWORDS, find_enclosing_method

_CODE_PATHSPECS = ["*.java", "*.c", "*.cpp", "*.cc", "*.h", "*.hpp", ":(exclude)**/node_modules/**"]
_VERY_COMMON_METHODS = {
    "getConnection", "closeConnection", "executeUpdate", "executeQuery",
    "run", "init", "start", "stop", "main", "toString", "getProperties",
}
_DECLARATION_START_RE = re.compile(
    r"^(?:public|protected|private|static|abstract|synchronized|final|void|boolean|int|long|String)\b")


def find_parent_jsp_guard_conditions(repo_root: Path, target_fragment_name: str, commit_hash: Optional[str]) -> List[dict]:
    frag_name = target_fragment_name.split("/")[-1]
    guards: List[dict] = []
    for wdir in find_webapp_dirs(repo_root):
        vdir = wdir / "view"
        sroot = vdir if vdir.exists() else wdir
        for jf in sroot.glob("**/*.jsp"):
            rel_path = str(jf.relative_to(repo_root)).replace("\\", "/")
            lines = read_repository_lines(repo_root, rel_path, commit_hash)
            for idx, ln in enumerate(lines, 1):
                if frag_name in ln and ("c:import" in ln or "jsp:include" in ln or "<%@ include" in ln):
                    guard_cond, guard_line, depth = None, None, 0
                    for i in range(idx - 2, max(-1, idx - 40), -1):
                        prev = lines[i].strip()
                        if "</c:if>" in prev or "</c:when>" in prev:
                            depth += 1
                        m_if = re.search(r'<c:(?:if|when)\s+test=[\'"]([^\'"]+)[\'"]', prev)
                        if m_if:
                            if depth == 0:
                                guard_cond = m_if.group(1)
                                guard_line = i + 1
                                break
                            depth -= 1
                    guards.append({"parent_file": rel_path, "import_line": idx, "guard_condition": guard_cond, "guard_line": guard_line})
    return guards


def _matched_call(raw_line: str, revision_prefix: str, call_re: "re.Pattern[str]") -> Optional[Tuple[str, int]]:
    """(file, line number) of a `git grep` line that calls the method; None for a comment, a string or a declaration"""
    line = raw_line[len(revision_prefix):] if raw_line.startswith(revision_prefix) else raw_line
    parts = line.split(":", 2)
    if len(parts) < 3 or not parts[1].isdigit():
        return None
    snippet = parts[2].strip()
    if snippet.startswith(("//", "*", "/*")):
        return None
    code = re.sub(r'"(?:\\.|[^"\\])*"', '""', re.sub(r"//.*$", "", snippet))
    is_declaration = _DECLARATION_START_RE.match(code) and "." not in code.split("(")[0]
    if is_declaration or not call_re.search(code):
        return None
    return parts[0], int(parts[1])


class _CallerSearch:
    """Methods that call a method, one hop at a time. A caller found once is not reported again"""

    def __init__(self, repo_root: Path, commit_hash: Optional[str]):
        self._repo_root = repo_root
        self._commit_hash = commit_hash
        self._seen: Set[str] = set()

    def _is_other_class(self, method: str, class_name: str, lines: List[str]) -> bool:
        # a very common name counts only in a file that mentions the class near its top (import, field)
        return method in _VERY_COMMON_METHODS and bool(class_name) and class_name not in "\n".join(lines[:120])

    def callers_of(self, method: str, own_file: str, class_name: str) -> List[Tuple[str, str, str]]:
        """(text, calling method, file), at most 20"""
        pattern = rf"\b{re.escape(method)}\s*\("
        res = git_grep(self._repo_root, ["-n", "-I"], pattern, self._commit_hash, _CODE_PATHSPECS)
        if res.returncode != 0:
            return []
        call_re = re.compile(pattern)
        revision_prefix = f"{self._commit_hash}:" if self._commit_hash else ""
        callers: List[Tuple[str, str, str]] = []
        for raw_line in split_lines(res.stdout):
            matched = _matched_call(raw_line, revision_prefix, call_re)
            if not matched:
                continue
            rel_path, line_no = matched
            lines = read_repository_lines(self._repo_root, rel_path, self._commit_hash)
            if rel_path != own_file and self._is_other_class(method, class_name, lines):
                continue
            caller = find_enclosing_method(lines, line_no, rel_path)
            if not caller or (rel_path == own_file and caller == method) or f"{rel_path}::{caller}" in self._seen:
                continue
            self._seen.add(f"{rel_path}::{caller}")
            callers.append((f"{Path(rel_path).name} :: {caller} (line {line_no})", caller, rel_path))
            if len(callers) >= 20:
                break
        return callers


def find_dynamic_callers(
    method_name: str, origin_file: str, repo_root: Path, commit_hash: Optional[str] = None, max_hops: int = 2
) -> List[str]:
    if not method_name or method_name in JAVA_CONTROL_KEYWORDS or len(method_name) < 3:
        return []
    search = _CallerSearch(repo_root, commit_hash)
    origin_class = Path(origin_file).stem if origin_file and origin_file != "user_specified" else ""
    direct = search.callers_of(method_name, origin_file, origin_class)
    callers = [text for text, _, _ in direct]
    if max_hops < 2:
        return callers
    for text, method, file_path in direct[:6]:
        if method in _VERY_COMMON_METHODS:
            continue
        for next_text, _, _ in search.callers_of(method, file_path, Path(file_path).stem)[:4]:
            chained = f"{text} -> {next_text}"
            if chained not in callers:
                callers.append(chained)
    return callers


def find_controller_endpoints(controller_or_method: str, ep_map: dict) -> List[dict]:
    parts = controller_or_method.split("->")[-1].split("::")
    raw_method = parts[-1].strip() if len(parts) > 1 else controller_or_method.strip()
    target_method = re.sub(r"\s*\(line\s+\d+\).*$", "", raw_method).strip()
    target_class = parts[0].split("\\")[-1].split("/")[-1].replace(".java", "").strip() if len(parts) > 1 else ""
    matched: List[dict] = []
    for ep, data in ep_map.items():
        for ctrl in data.get("controllers", []):
            c_class = ctrl.get("class_name", "")
            c_method = ctrl.get("method", "")
            if (target_method and target_method.lower() == c_method.lower()) or (
                target_class and target_class in c_class and (target_method in c_method or not target_method)
            ):
                matched.append(
                    {
                        "endpoint": ep,
                        "controller": f"{c_class}::{c_method}",
                        "controller_file": ctrl.get("controller_file", ""),
                        "frontend_callers": data.get("frontend_callers", []),
                    }
                )
    return matched
