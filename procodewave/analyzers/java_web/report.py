"""Analysis result > Markdown, finding count"""
from typing import Any, Dict, List

from procodewave.i18n import t

def _header_lines(report: Dict[str, Any], index_warning: str) -> List[str]:
    md = [
        t("# ProCodeWave local impact and static analysis report"),
        t("- **Repository**: `{repo}` (`{root}`)", repo=report['repo'], root=report['repo_root']),
        t("- **Target**: `{target}`", target=report['target']),
        t("- **Index status**: SQL={sql}, Endpoint={endpoint}, Joern={joern}",
          sql='OK' if report['has_sql_index'] else 'MISSING',
          endpoint='OK' if report['has_endpoint_index'] else 'MISSING',
          joern='OK' if report['has_joern_index'] else 'FALLBACK(git grep)'),
    ]
    if index_warning:
        md.append(t("- **Note**: {note}", note=index_warning))
    names = ', '.join(f'`{f}`' for f in report['changed_files'][:20]) or t('(none)')
    md.append(t("- **Changed files ({count})**: {files}", count=len(report['changed_files']), files=names))
    md.append("")
    return md


def _warning_lines(report: Dict[str, Any]) -> List[str]:
    """Static warning sections; an empty list adds no section"""
    md: List[str] = []
    if report["runtime_warnings"]:
        md.append(t("## [Static warning] Possible runtime NPE / Error / leak"))
        for w in report["runtime_warnings"]:
            md.append(f"- **{w['type']}**: {w['message']}")
            md.append(t("  - Code: `{code}`", code=w['code_snippet']))
        md.append("")

    if report["security_warnings"]:
        md.append(t("## [Static warning] Places needing a security review"))
        for s in report["security_warnings"]:
            md.append(f"- **{s['type']}** (`{s['location']}`): {s['message']} — `{s['snippet']}`")
        md.append("")

    if report["call_inconsistencies"]:
        md.append(t("## [Static warning] Possibly missing companion call (Call Inconsistency)"))
        for inc in report["call_inconsistencies"]:
            md.append(t("- `{file}:{line}` ({branch}): `{missing}` may be missing after `{call}`", file=inc['file'],
                        line=inc['line'], branch=inc['branch'], missing=inc['missing_call'], call=inc['core_call']))
        md.append("")

    if report["unread_dto_getters"]:
        md.append(t("## [Static warning] New DTO getter is unused"))
        for ug in report["unread_dto_getters"]:
            md.append(f"- `{ug['dto_file']}` `{ug['getter_name']}()`: {ug['message']}")
        md.append("")
    return md


def _audit_lines(report: Dict[str, Any]) -> List[str]:
    sa = report.get("sibling_audit") or {}
    if not (sa.get("sibling_diffs") or sa.get("constant_refs")):
        return []
    md = [t("## [Audit] Call asymmetry between sibling files and status/type constant references")]
    for grp in sa.get("sibling_diffs", []):
        md.append(t("### Group `{group}`", group=grp['group']))
        for d in grp["diffs"]:
            md.append(t("- `{call}()`: present=[{present}] / **missing=[{missing}]**", call=d['call'],
                        present=', '.join(d['present_in']), missing=', '.join(d['missing_in'])))
    for cname, refs in sa.get("constant_refs", {}).items():
        shown = "; ".join(f"`{r}`" for r in refs[:4]) if refs else t("(no other reference in the repository)")
        md.append(t("- References of constant `{name}` ({count}): {refs}", name=cname, count=len(refs), refs=shown))
    md.append("")
    return md


def _outline_lines(report: Dict[str, Any]) -> List[str]:
    if not report.get("outlines"):
        return []
    md = [t("## [Reference] Symbol outline of changed files (RepoMap)")]
    for ol in report["outlines"]:
        md.append(t("- `{file}` ({count} lines)", file=ol['file'], count=ol['line_count']))
        for sym in ol["symbols"][:12]:
            md.append(f"  - {sym}")
    md.append("")
    return md


def _impact_path_lines(number: int, p: Dict[str, Any]) -> List[str]:
    """One impact path: guards, SQL, callers, reached views"""
    md = [t("### Path {number}. [{kind}] `{name}` (`{file}`)", number=number, kind=p['origin_type'].upper(),
            name=p['origin_name'], file=p['origin_file'])]
    for pg in p.get("parent_guards") or []:
        cond = (f"`{pg['guard_condition']}` (line {pg['guard_line']})" if pg.get("guard_condition")
                else t("none (always loaded)"))
        md.append(t("- Parent view guard: `{file}:{line}` -> {condition}", file=pg['parent_file'],
                    line=pg['import_line'], condition=cond))
    if p.get("sql_info"):
        si = p["sql_info"]
        md.append(t("- SQL/tables: `{tables}` ({kind}, `{file}`)", tables=', '.join(si['tables']) or 'None',
                    kind=si['query_type'], file=si['xml_file']))
    if p.get("backend_callers"):
        src_tag = (t(" ({count} from Joern)", count=p['joern_caller_count']) if p.get("joern_caller_count")
                   else t(" (live git grep tracing)"))
        md.append(t("- Backend callers{source}:", source=src_tag))
        for c in p["backend_callers"][:8]:
            md.append(f"  - `{c}`")
        if len(p["backend_callers"]) > 8:
            md.append(t("  - *({count} more omitted)*", count=len(p['backend_callers']) - 8))
    if p.get("impacted_views"):
        md.append(t("- Reached views/endpoints:"))
        for v in p["impacted_views"][:8]:
            md.append(f"  - `[{v['endpoint']}]` `{v['file']}:{v['line']}`")
    elif p.get("impacted_controllers"):
        md.append(t("- Reached controllers/entry points: `{names}`", names=', '.join(p['impacted_controllers'][:8])))
    else:
        md.append(t("- Reached views: no directly connected view (internal logic)"))
    md.append("")
    return md


def format_markdown_report(report: Dict[str, Any], index_warning: str = "") -> str:
    """Header > warnings > audit > outline > impact paths"""
    md = _header_lines(report, index_warning) + _warning_lines(report) + _audit_lines(report) + _outline_lines(report)
    md.append(t("## [Impact path] SQL <-> Java/Joern <-> Controller <-> JSP/JS"))
    if not report["impact_paths"]:
        md.append(t("> No impact path found."))
        return "\n".join(md)
    for number, path in enumerate(report["impact_paths"], 1):
        md.extend(_impact_path_lines(number, path))
    return "\n".join(md)


_FINDING_KEYS = ("runtime_warnings", "security_warnings", "call_inconsistencies", "unread_dto_getters")


def count_findings(report: dict) -> int:
    return sum(len(report.get(k) or []) for k in _FINDING_KEYS)
