"""영향 경로 추적: 호출자, 엔드포인트, 부모 화면 가드"""
import re
from pathlib import Path
from procodewave.git_ops import find_webapp_dirs, read_repo_lines, run_git
from typing import Dict, List, Optional, Tuple
from .source import JAVA_CONTROL_KEYWORDS, find_enclosing_method

def find_parent_jsp_guard_conditions(repo_root: Path, target_fragment_name: str, commit_hash: Optional[str]) -> List[dict]:
    frag_name = target_fragment_name.split("/")[-1]
    guards: List[dict] = []
    for wdir in find_webapp_dirs(repo_root):
        vdir = wdir / "view"
        sroot = vdir if vdir.exists() else wdir
        for jf in sroot.glob("**/*.jsp"):
            rel_path = str(jf.relative_to(repo_root)).replace("\\", "/")
            lines = read_repo_lines(repo_root, rel_path, commit_hash)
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


def find_dynamic_callers(
    method_name: str, origin_file: str, repo_root: Path, commit_hash: Optional[str] = None, max_hops: int = 2
) -> List[str]:
    if not method_name or method_name in JAVA_CONTROL_KEYWORDS or len(method_name) < 3:
        return []
    very_common = {
        "getConnection", "closeConnection", "executeUpdate", "executeQuery",
        "run", "init", "start", "stop", "main", "toString", "getProperties",
    }
    callers: List[str] = []
    seen = set()
    file_cache: Dict[str, List[str]] = {}
    origin_class = Path(origin_file).stem if origin_file and origin_file != "user_specified" else ""

    def search_hop(target_m: str, cur_file: str, cur_class: str) -> List[Tuple[str, str, str]]:
        hop_res: List[Tuple[str, str, str]] = []
        pattern = rf"\b{re.escape(target_m)}\s*\("
        cmd = ["grep", "-n", "-I", "-E", pattern]
        if commit_hash:
            cmd.append(commit_hash)
        cmd.extend(["--", "*.java", "*.c", "*.cpp", "*.cc", "*.h", "*.hpp", ":(exclude)**/node_modules/**"])
        res = run_git(repo_root, cmd)
        if res.returncode != 0:
            return hop_res
        call_re = re.compile(pattern)
        prefix = f"{commit_hash}:" if commit_hash else ""
        for raw_line in res.stdout.splitlines():
            line = raw_line[len(prefix):] if prefix and raw_line.startswith(prefix) else raw_line
            parts = line.split(":", 2)
            if len(parts) < 3:
                continue
            rel_path, line_str, snippet = parts[0], parts[1], parts[2].strip()
            if snippet.startswith(("//", "*", "/*")):
                continue
            clean_snip = re.sub(r'"(?:\\.|[^"\\])*"', '""', re.sub(r"//.*$", "", snippet))
            if not call_re.search(clean_snip):
                continue
            if re.match(r"^(?:public|protected|private|static|abstract|synchronized|final|void|boolean|int|long|String)\b", clean_snip) and "." not in clean_snip.split("(")[0]:
                continue
            try:
                line_no = int(line_str)
            except ValueError:
                continue
            if rel_path not in file_cache:
                file_cache[rel_path] = read_repo_lines(repo_root, rel_path, commit_hash)
            flines = file_cache[rel_path]
            if target_m in very_common and cur_class and rel_path != cur_file:
                if cur_class not in "\n".join(flines[:120]):
                    continue
            enc = find_enclosing_method(flines, line_no, rel_path)
            if not enc or (rel_path == cur_file and enc == target_m):
                continue
            dedup_key = f"{rel_path}::{enc}"
            if dedup_key not in seen:
                seen.add(dedup_key)
                entry = f"{Path(rel_path).name} :: {enc} (line {line_no})"
                hop_res.append((entry, enc, rel_path))
                if len(hop_res) >= 20:
                    break
        return hop_res

    hop1 = search_hop(method_name, origin_file, origin_class)
    for c_entry, _, _ in hop1:
        callers.append(c_entry)
    if max_hops >= 2:
        for c_entry, c_method, c_file in hop1[:6]:
            if c_method not in very_common:
                hop2 = search_hop(c_method, c_file, Path(c_file).stem)
                for h2_entry, _, _ in hop2[:4]:
                    chained = f"{c_entry} -> {h2_entry}"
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
