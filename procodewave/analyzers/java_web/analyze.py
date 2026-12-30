"""Run the analysis: load indexes > checks > impact paths"""
import json
import re
from pathlib import Path
from procodewave.i18n import t
from procodewave.core.redact import Redactor
from procodewave.joern_indexer import load_joern_callers
from .lints import lint_runtime_and_security
from procodewave.repository_files import read_repository_lines
from typing import Any, Callable, Dict, List, Optional, Tuple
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


def _collect_targets(diff_changes: List[dict]) -> List[Tuple[str, str, str]]:
    """Changed items > (kind, name, file) starting points of impact tracing"""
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

    # keep at most 40 starting points, shared config and SQL first
    if len(targets) > 40:
        prio = {"filter_config": 0, "sql": 1, "method": 2, "frontend": 3}
        targets = sorted(targets, key=lambda target: prio.get(target[0], 9))[:40]
    return targets


def _append_unique(items: list, value) -> None:
    if value not in items:
        items.append(value)


def _find_sql_data(sql_map: dict, sql_id: str) -> Optional[dict]:
    sql_data = sql_map.get(sql_id)
    if sql_data:
        return sql_data
    for key, value in sql_map.items():
        if key.endswith(f".{sql_id}") or value.get("id") == sql_id:
            return value
    return sql_data


def _trace_sql(item: dict, sql_id: str, sql_map: dict, repo_root: Path, commit_hash: Optional[str],
               enqueue_method: Callable[[str, str], None]) -> None:
    """SQL id > tables, then DAO methods queued for caller tracing"""
    sql_data = _find_sql_data(sql_map, sql_id)
    if sql_data:
        item["sql_info"] = {
            "query_key": sql_data.get("query_key"),
            "query_type": sql_data.get("query_type"),
            "tables": sql_data.get("tables", []),
            "xml_file": sql_data.get("xml_file"),
        }
        for caller in sql_data.get("dao_callers", []):
            if caller.get("method"):
                enqueue_method(caller.get("method"), caller.get("java_file", ""))
        return
    # no index entry: search Java sources for the id
    for jf_rel, _content in _git_grep_working_and_tracked(repo_root, re.escape(sql_id), ["*.java"], commit_hash):
        flines = read_repository_lines(repo_root, jf_rel, commit_hash)
        for idx, ln in enumerate(flines, 1):
            if sql_id in ln:
                dao_method = find_enclosing_method(flines, idx, jf_rel)
                if dao_method:
                    enqueue_method(dao_method, jf_rel)
                break


def _add_controller_views(item: dict, controller: str, ep_map: dict) -> None:
    for link in find_controller_endpoints(controller, ep_map):
        for fc in link.get("frontend_callers", []):
            _append_unique(item["impacted_views"], {
                "endpoint": link["endpoint"],
                "file": fc["file"],
                "line": fc["line"],
                "snippet": fc.get("code_snippet", ""),
            })


def _trace_method(item: dict, method: str, rel_file: str, joern_callers: dict, ep_map: dict, repo_root: Path,
                  commit_hash: Optional[str]) -> None:
    """Method > callers (Joern + text search) > controllers, views, background entry points"""
    callers = list(joern_callers.get(method, []))
    item["joern_caller_count"] = len(callers)
    for caller in find_dynamic_callers(method, rel_file, repo_root, commit_hash=commit_hash, max_hops=2):
        _append_unique(callers, caller)
    item["backend_callers"] = callers

    for caller in callers:
        if "Controller" in caller:
            _append_unique(item["impacted_controllers"], caller)
            _add_controller_views(item, caller, ep_map)
        elif any(kw in caller for kw in ("Thread", "Daemon", "Scheduler", "Schedule", "Main", "Runner", "Job")):
            _append_unique(item["impacted_controllers"], caller)


def _trace_frontend(item: dict, rel_file: str, ep_map: dict, repo_root: Path, commit_hash: Optional[str]) -> None:
    """JSP/JS file > parent view guards, called endpoints and their controllers"""
    item["origin_type"] = "FRONTEND_UI"
    norm_tf = rel_file.replace("\\", "/")
    item["parent_guards"] = find_parent_jsp_guard_conditions(repo_root, norm_tf, commit_hash)
    for ep, data in ep_map.items():
        for fc in data.get("frontend_callers", []):
            if norm_tf in fc.get("file", "") or fc.get("file", "") in norm_tf:
                for ctrl in data.get("controllers", []):
                    _append_unique(item["impacted_controllers"], f"{ctrl.get('class_name')}::{ctrl.get('method')}")
                item["impacted_views"].append(
                    {"endpoint": ep, "file": rel_file, "line": fc.get("line", 1), "snippet": fc.get("code_snippet", "")}
                )
                break


def _trace_filter_config(item: dict, rel_file: str, diff_text: str) -> None:
    """Shared filter/interceptor: list the URLs mentioned in the diff"""
    url_hits = sorted(set(re.findall(r'([a-zA-Z0-9_\.-]+\.(?:do|action|json|jsp|html|api))', diff_text, re.I)))
    item["impacted_views"].append(
        {
            "endpoint": "/* (Global Filter / Interceptor)",
            "file": rel_file,
            "line": 1,
            "snippet": t("Shared filter/interceptor changed (related URLs found: {count}: {urls})",
                         count=len(url_hits), urls=", ".join(url_hits[:5])),
        }
    )


def _trace_impact_paths(diff_changes: List[dict], diff_text: str, repo_root: Path, commit_hash: Optional[str],
                        sql_map: dict, ep_map: dict, joern_callers: dict) -> List[dict]:
    """Starting points > impact paths (queue grows while SQL ids resolve to DAO methods)"""
    targets = _collect_targets(diff_changes)
    visited_methods: set = set()

    def enqueue_method(method: str, rel_file: str) -> None:
        if method not in visited_methods:
            visited_methods.add(method)
            targets.append(("method", method, rel_file))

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
            _trace_sql(item, t_val, sql_map, repo_root, commit_hash, enqueue_method)
        elif t_type == "method":
            _trace_method(item, t_val, t_file, joern_callers, ep_map, repo_root, commit_hash)
        elif t_type == "frontend":
            _trace_frontend(item, t_file, ep_map, repo_root, commit_hash)
        elif t_type == "filter_config":
            _trace_filter_config(item, t_file, diff_text)
        impact_paths.append(item)
    return impact_paths


def analyze_changes(
    repo_root: Path,
    cache_dir: Path,
    diff_text: str,
    target_label: str,
    commit_hash: Optional[str] = None,
) -> Dict[str, Any]:
    """Load indexes > static checks > impact paths > report data"""
    sql_map, ep_map = load_json_cache(cache_dir)
    joern_callers = load_joern_callers(cache_dir)

    # static checks on the diff
    changed_files = sorted(set(re.findall(r"(?m)^diff --git a/\S+ b/(\S+)", diff_text or "")))
    runtime_warnings, security_warnings = lint_runtime_and_security(diff_text, repo_root, commit_hash)
    call_inconsistencies = check_companion_call_inconsistencies(diff_text, repo_root, commit_hash)
    dto_readers: List[dict] = []
    unread_dto_getters = check_unused_dto_getters(diff_text, repo_root, commit_hash, dto_readers)
    diff_changes = parse_diff_changes(repo_root, diff_text, commit_hash)
    sibling_audit = run_sibling_and_constant_audit(repo_root, diff_text, changed_files, commit_hash)
    outlines = build_changed_outlines(repo_root, changed_files, commit_hash)

    impact_paths = _trace_impact_paths(diff_changes, diff_text, repo_root, commit_hash, sql_map, ep_map, joern_callers)

    redactor = Redactor([diff_text or ""] + ["\n".join(read_repository_lines(repo_root, f, commit_hash))
                                             for f in changed_files])
    return redactor.clean_any({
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
    })
