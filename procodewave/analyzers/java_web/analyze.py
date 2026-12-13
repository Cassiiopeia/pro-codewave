"""Run the analysis: load indexes > checks > impact paths"""
import json
import re
from pathlib import Path
from procodewave.i18n import t
from procodewave.joern_indexer import load_joern_callers
from .lints import lint_runtime_and_security
from procodewave.git_ops import read_repo_lines
from typing import Any, Dict, List, Optional, Tuple
from .source import _git_grep_working_and_tracked, find_enclosing_method, parse_diff_changes
from .audit import build_changed_outlines, run_sibling_and_constant_audit
from .consistency import check_companion_call_inconsistencies, check_unused_dto_getters
from .impact import find_controller_endpoints, find_dynamic_callers, find_parent_jsp_guard_conditions

def load_json_cache(cache_dir: Path) -> Tuple[dict, dict]:
    sql_map, ep_map = {}, {}
    sql_file = cache_dir / "sql_mapping.json"
    ep_file = cache_dir / "endpoint_mapping.json"
    if sql_file.exists():
        try:
            sql_map = json.loads(sql_file.read_text(encoding="utf-8"))
        except Exception:
            sql_map = {}
    if ep_file.exists():
        try:
            ep_map = json.loads(ep_file.read_text(encoding="utf-8"))
        except Exception:
            ep_map = {}
    return sql_map, ep_map


def analyze_changes(
    repo_root: Path,
    cache_dir: Path,
    diff_text: str,
    target_label: str,
    commit_hash: Optional[str] = None,
) -> Dict[str, Any]:
    sql_map, ep_map = load_json_cache(cache_dir)
    joern_callers = load_joern_callers(cache_dir)

    changed_files = sorted(set(re.findall(r"(?m)^diff --git a/\S+ b/(\S+)", diff_text or "")))
    runtime_warnings, security_warnings = lint_runtime_and_security(diff_text, repo_root, commit_hash)
    call_inconsistencies = check_companion_call_inconsistencies(diff_text, repo_root, commit_hash)
    dto_readers: List[dict] = []
    unread_dto_getters = check_unused_dto_getters(diff_text, repo_root, commit_hash, dto_readers)
    diff_changes = parse_diff_changes(repo_root, diff_text, commit_hash)
    sibling_audit = run_sibling_and_constant_audit(repo_root, diff_text, changed_files, commit_hash)
    outlines = build_changed_outlines(repo_root, changed_files, commit_hash)

    targets: List[Tuple[str, str, str]] = []
    seen_filter_files = set()
    for ch in diff_changes:
        f = ch["file"]
        if not f:
            continue
        if not f.endswith((".jsp", ".js")) and any(kw in f.lower() for kw in ("filter", "interceptor", "web.xml")):
            if f not in seen_filter_files:
                seen_filter_files.add(f)
                targets.append(("filter_config", f, f))
        elif f.endswith(".xml") and ch["xml_id"]:
            targets.append(("sql", ch["xml_id"], f))
        elif ch["method"]:
            targets.append(("method", ch["method"], f))
        elif f.endswith((".js", ".jsp")):
            targets.append(("frontend", f, f))

    if len(targets) > 40:
        prio = {"filter_config": 0, "sql": 1, "method": 2, "frontend": 3}
        targets = sorted(targets, key=lambda t: prio.get(t[0], 9))[:40]

    visited_methods = set()
    impact_paths: List[dict] = []

    for t_type, t_val, t_file in targets:
        item: Dict[str, Any] = {
            "origin_type": t_type,
            "origin_name": t_val,
            "origin_file": t_file,
            "sql_info": None,
            "backend_callers": [],
            "joern_caller_count": 0,
            "impacted_controllers": [],
            "impacted_views": [],
            "parent_guards": [],
        }

        if t_type == "sql":
            sql_data = sql_map.get(t_val)
            if not sql_data:
                for k, v in sql_map.items():
                    if k.endswith(f".{t_val}") or v.get("id") == t_val:
                        sql_data = v
                        break
            if sql_data:
                item["sql_info"] = {
                    "query_key": sql_data.get("query_key"),
                    "query_type": sql_data.get("query_type"),
                    "tables": sql_data.get("tables", []),
                    "xml_file": sql_data.get("xml_file"),
                }
                for caller in sql_data.get("dao_callers", []):
                    m_name = caller.get("method")
                    if m_name and m_name not in visited_methods:
                        visited_methods.add(m_name)
                        targets.append(("method", m_name, caller.get("java_file", "")))
            else:
                for jf_rel, content in _git_grep_working_and_tracked(repo_root, re.escape(t_val), ["*.java"], commit_hash):
                    flines = read_repo_lines(repo_root, jf_rel, commit_hash)
                    for idx, ln in enumerate(flines, 1):
                        if t_val in ln:
                            dao_m = find_enclosing_method(flines, idx, jf_rel)
                            if dao_m and dao_m not in visited_methods:
                                visited_methods.add(dao_m)
                                targets.append(("method", dao_m, jf_rel))
                            break

        elif t_type == "method":
            j_callers = list(joern_callers.get(t_val, []))
            item["joern_caller_count"] = len(j_callers)
            d_callers = find_dynamic_callers(t_val, t_file, repo_root, commit_hash=commit_hash, max_hops=2)
            merged_callers = list(j_callers)
            for dc in d_callers:
                if dc not in merged_callers:
                    merged_callers.append(dc)
            item["backend_callers"] = merged_callers

            for c in merged_callers:
                if "Controller" in c:
                    if c not in item["impacted_controllers"]:
                        item["impacted_controllers"].append(c)
                    for link in find_controller_endpoints(c, ep_map):
                        for fc in link.get("frontend_callers", []):
                            v_entry = {
                                "endpoint": link["endpoint"],
                                "file": fc["file"],
                                "line": fc["line"],
                                "snippet": fc.get("code_snippet", ""),
                            }
                            if v_entry not in item["impacted_views"]:
                                item["impacted_views"].append(v_entry)
                elif any(kw in c for kw in ("Thread", "Daemon", "Scheduler", "Schedule", "Main", "Runner", "Job")):
                    if c not in item["impacted_controllers"]:
                        item["impacted_controllers"].append(c)

        elif t_type == "frontend":
            item["origin_type"] = "FRONTEND_UI"
            norm_tf = t_file.replace("\\", "/")
            item["parent_guards"] = find_parent_jsp_guard_conditions(repo_root, norm_tf, commit_hash)
            for ep, data in ep_map.items():
                for fc in data.get("frontend_callers", []):
                    if norm_tf in fc.get("file", "") or fc.get("file", "") in norm_tf:
                        for ctrl in data.get("controllers", []):
                            cs = f"{ctrl.get('class_name')}::{ctrl.get('method')}"
                            if cs not in item["impacted_controllers"]:
                                item["impacted_controllers"].append(cs)
                        item["impacted_views"].append(
                            {"endpoint": ep, "file": t_file, "line": fc.get("line", 1), "snippet": fc.get("code_snippet", "")}
                        )
                        break

        elif t_type == "filter_config":
            url_hits = sorted(set(re.findall(r'([a-zA-Z0-9_\.-]+\.(?:do|action|json|jsp|html|api))', diff_text, re.I)))
            item["impacted_views"].append(
                {
                    "endpoint": "/* (Global Filter / Interceptor)",
                    "file": t_file,
                    "line": 1,
                    "snippet": t("Shared filter/interceptor changed (related URLs found: {count}: {urls})",
                                 count=len(url_hits), urls=", ".join(url_hits[:5])),
                }
            )

        impact_paths.append(item)

    return {
        "target": target_label,
        "repo": repo_root.name,
        "repo_root": str(repo_root),
        "cache_dir": str(cache_dir),
        "has_sql_index": bool(sql_map),
        "has_endpoint_index": bool(ep_map),
        "has_joern_index": bool(joern_callers),
        "changed_files": changed_files,
        "changed_items": diff_changes,
        "runtime_warnings": runtime_warnings,
        "security_warnings": security_warnings,
        "call_inconsistencies": call_inconsistencies,
        "unread_dto_getters": unread_dto_getters,
        "dto_getter_readers": dto_readers,
        "sibling_audit": sibling_audit,
        "outlines": outlines,
        "impact_paths": impact_paths,
    }
