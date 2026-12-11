"""분석 결과 > Markdown, 지적 건수"""
from typing import Any, Dict, List

def format_markdown_report(report: Dict[str, Any], index_warning: str = "") -> str:
    md: List[str] = [
        f"# ProCodeWave 로컬 영향도 및 정적 분석 리포트",
        f"- **저장소**: `{report['repo']}` (`{report['repo_root']}`)",
        f"- **분석 대상**: `{report['target']}`",
        f"- **인덱스 상태**: SQL={'OK' if report['has_sql_index'] else 'MISSING'}, Endpoint={'OK' if report['has_endpoint_index'] else 'MISSING'}, Joern={'OK' if report['has_joern_index'] else 'FALLBACK(git grep)'}",
    ]
    if index_warning:
        md.append(f"- **안내**: {index_warning}")
    md.append(f"- **변경 파일 ({len(report['changed_files'])}개)**: {', '.join(f'`{f}`' for f in report['changed_files'][:20]) or '(없음)'}")
    md.append("")

    if report["runtime_warnings"]:
        md.append("## [정적 경고] 런타임 NPE / Error / 누수 의심")
        for w in report["runtime_warnings"]:
            md.append(f"- **{w['type']}**: {w['message']}")
            md.append(f"  - 코드: `{w['code_snippet']}`")
        md.append("")

    if report["security_warnings"]:
        md.append("## [정적 경고] 보안 검토 필요 지점")
        for s in report["security_warnings"]:
            md.append(f"- **{s['type']}** (`{s['location']}`): {s['message']} — `{s['snippet']}`")
        md.append("")

    if report["call_inconsistencies"]:
        md.append("## [정적 경고] 동반 호출 누락 의심 (Call Inconsistency)")
        for inc in report["call_inconsistencies"]:
            md.append(f"- `{inc['file']}:{inc['line']}` ({inc['branch']}): `{inc['core_call']}` 뒤 `{inc['missing_call']}` 누락 의심")
        md.append("")

    if report["unread_dto_getters"]:
        md.append("## [정적 경고] 신규 DTO Getter 미사용")
        for ug in report["unread_dto_getters"]:
            md.append(f"- `{ug['dto_file']}` `{ug['getter_name']}()`: {ug['message']}")
        md.append("")

    sa = report.get("sibling_audit") or {}
    if sa.get("sibling_diffs") or sa.get("constant_refs"):
        md.append("## [감사] 형제 파일 호출 비대칭 및 상태/타입 상수 참조처")
        for grp in sa.get("sibling_diffs", []):
            md.append(f"### 그룹 `{grp['group']}`")
            for d in grp["diffs"]:
                md.append(f"- `{d['call']}()`: 있음=[{', '.join(d['present_in'])}] / **없음=[{', '.join(d['missing_in'])}]**")
        for cname, refs in sa.get("constant_refs", {}).items():
            md.append(f"- 상수 `{cname}` 참조처({len(refs)}건): " + ("; ".join(f"`{r}`" for r in refs[:4]) if refs else "(저장소 내 추가 참조 없음)"))
        md.append("")

    if report.get("outlines"):
        md.append("## [참고] 변경 파일 심볼 목차 (RepoMap)")
        for ol in report["outlines"]:
            md.append(f"- `{ol['file']}` ({ol['line_count']}줄)")
            for sym in ol["symbols"][:12]:
                md.append(f"  - {sym}")
        md.append("")

    md.append("## [영향 경로] SQL <-> Java/Joern <-> Controller <-> JSP/JS")
    if not report["impact_paths"]:
        md.append("> 탐지된 영향 경로가 없습니다.")
        return "\n".join(md)

    for idx, p in enumerate(report["impact_paths"], 1):
        md.append(f"### 경로 {idx}. [{p['origin_type'].upper()}] `{p['origin_name']}` (`{p['origin_file']}`)")
        if p.get("parent_guards"):
            for pg in p["parent_guards"]:
                cond = f"`{pg['guard_condition']}` (line {pg['guard_line']})" if pg.get("guard_condition") else "없음 (무조건 로딩)"
                md.append(f"- 부모 화면 가드: `{pg['parent_file']}:{pg['import_line']}` -> {cond}")
        if p.get("sql_info"):
            si = p["sql_info"]
            md.append(f"- SQL/테이블: `{', '.join(si['tables']) or 'None'}` ({si['query_type']}, `{si['xml_file']}`)")
        if p.get("backend_callers"):
            src_tag = f" (Joern {p['joern_caller_count']}건 포함)" if p.get("joern_caller_count") else " (git grep 동적 추적)"
            md.append(f"- 백엔드 호출자{src_tag}:")
            for c in p["backend_callers"][:8]:
                md.append(f"  - `{c}`")
            if len(p["backend_callers"]) > 8:
                md.append(f"  - *(외 {len(p['backend_callers']) - 8}건 생략)*")
        if p.get("impacted_views"):
            md.append("- 도달 화면/엔드포인트:")
            for v in p["impacted_views"][:8]:
                md.append(f"  - `[{v['endpoint']}]` `{v['file']}:{v['line']}`")
        elif p.get("impacted_controllers"):
            md.append(f"- 도달 컨트롤러/진입점: `{', '.join(p['impacted_controllers'][:8])}`")
        else:
            md.append("- 도달 화면: 직접 연결된 화면 없음 (내부 로직)")
        md.append("")

    return "\n".join(md)


_FINDING_KEYS = ("runtime_warnings", "security_warnings", "call_inconsistencies", "unread_dto_getters")


def count_findings(report: dict) -> int:
    return sum(len(report.get(k) or []) for k in _FINDING_KEYS)
