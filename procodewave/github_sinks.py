"""GitHub 싱크: SARIF 업로드, PR 인라인 리뷰, Check Run (stdlib only).

`api(method, path, data=None)` 는 주입 가능하며 실패 시 `.code` 속성이 있는 RuntimeError 를 던진다
(`github_report.make_api` 참고).
"""
import base64
import gzip
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

MAX_INLINE = 30
SEVERITY_ORDER = ["info", "low", "medium", "high", "critical"]
BADGES = {"critical": "🔴 CRITICAL", "high": "🟠 HIGH", "medium": "🟡 MEDIUM",
          "low": "🔵 LOW", "info": "⚪ INFO"}
MARKER_RE = re.compile(r"<!-- procodewave:(.*?) -->")
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def marker(f: Any) -> str:
    return f"<!-- procodewave:{f.rule_id}:{f.file}:{f.line} -->"


def parse_diff_lines(diff_text: str) -> Dict[str, Set[int]]:
    """unified diff -> {새 파일 경로: 코멘트 가능한(추가/문맥) 새쪽 줄 번호 집합}."""
    out: Dict[str, Set[int]] = {}
    cur: Optional[Set[int]] = None
    new_ln = 0
    in_hunk = False
    for line in (diff_text or "").splitlines():
        if line.startswith("diff --git "):
            cur, in_hunk = None, False
        elif not in_hunk and line.startswith("+++ "):
            p = line[4:].split("\t")[0].strip()
            if p == "/dev/null":
                cur = None
            else:
                if p.startswith("b/"):
                    p = p[2:]
                cur = out.setdefault(p.strip('"'), set())
        elif line.startswith("@@"):
            m = HUNK_RE.match(line)
            if m and cur is not None:
                new_ln, in_hunk = int(m.group(1)), True
            else:
                in_hunk = False
        elif in_hunk and cur is not None:
            if line.startswith("+"):
                cur.add(new_ln); new_ln += 1
            elif line.startswith("-") or line.startswith("\\"):
                pass
            else:  # 문맥 줄
                cur.add(new_ln); new_ln += 1
    return out


def _norm(path: str) -> str:
    p = (path or "").replace("\\", "/")
    return p[2:] if p.startswith("./") else p


def finding_body(f: Any) -> str:
    sev = (getattr(f, "severity", "") or "info").lower()
    parts = [f"**{BADGES.get(sev, sev.upper())}** {f.message}"]
    ev = (getattr(f, "evidence", "") or "").strip("\n")
    if ev:
        fence = "````" if "```" in ev else "```"
        parts.append(f"{fence}\n{ev[:800]}\n{fence}")
    parts.append(f"`{f.rule_id}`")
    parts.append(marker(f))
    return "\n\n".join(parts)


def upload_sarif(api, repo: str, commit_sha: str, ref: str, sarif: dict) -> str:
    """Code Scanning 업로드. 403/404(GHAS 없음 등)는 건너뜀 노트를 반환, 그 외 예외는 전파."""
    raw = json.dumps(sarif, ensure_ascii=False).encode("utf-8")
    payload = {"commit_sha": commit_sha, "ref": ref,
               "sarif": base64.b64encode(gzip.compress(raw)).decode("ascii")}
    try:
        api("POST", f"/repos/{repo}/code-scanning/sarifs", payload)
    except RuntimeError as e:
        if getattr(e, "code", None) in (403, 404):
            return ("SARIF 업로드 생략: Code Scanning 사용 불가 "
                    "(private 저장소는 GitHub Advanced Security 필요 또는 security-events 권한 없음)")
        raise
    return "SARIF 업로드 완료"


def _list_comments(api, repo: str, pr_number: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for page in range(1, 51):
        items = api("GET", f"/repos/{repo}/pulls/{pr_number}/comments?per_page=100&page={page}") or []
        out.extend(items)
        if len(items) < 100:
            break
    return out


def existing_markers(comments: Iterable[Dict[str, Any]]) -> Set[str]:
    s: Set[str] = set()
    for c in comments:
        s.update(m.group(1) for m in MARKER_RE.finditer(c.get("body") or ""))
    return s


def post_pr_review(api, repo: str, pr_number: int, commit_sha: str, findings: List[Any],
                   diff_text: str, summary_md: str, max_inline: int = MAX_INLINE) -> Dict[str, Any]:
    """diff 안의 줄에 해당하는 finding 만 인라인 코멘트로, 나머지는 리뷰 본문에. 재실행 시 중복 생략.

    반환: {posted, inline, duplicates, overflow(list[Finding]), url}.
    새 인라인 코멘트가 없으면 리뷰를 게시하지 않는다(호출자가 overflow 를 요약에 포함)."""
    lines = parse_diff_lines(diff_text)
    try:
        seen = existing_markers(_list_comments(api, repo, pr_number))
    except RuntimeError as e:
        if getattr(e, "code", None) not in (403, 404):
            raise
        seen = set()
    comments: List[Dict[str, Any]] = []
    overflow: List[Any] = []
    dup = 0
    for f in findings:
        path = _norm(f.file)
        if f"{f.rule_id}:{f.file}:{f.line}" in seen:
            dup += 1
            continue
        if f.line in lines.get(path, ()) and len(comments) < max_inline:
            comments.append({"path": path, "line": int(f.line), "side": "RIGHT",
                             "body": finding_body(f)})
        else:
            overflow.append(f)
    res = {"posted": False, "inline": len(comments), "duplicates": dup, "overflow": overflow, "url": ""}
    if not comments:
        return res
    body = summary_md or "ProCodeWave 인라인 리뷰"
    if overflow:
        body += "\n\n**diff 밖/한도 초과 지적 사항**\n" + "\n".join(
            f"- `{o.file}:{o.line}` [{(o.severity or '').upper()}] {o.message} (`{o.rule_id}`)"
            for o in overflow[:50])
    r = api("POST", f"/repos/{repo}/pulls/{pr_number}/reviews",
            {"commit_id": commit_sha, "event": "COMMENT", "body": body, "comments": comments})
    res["posted"] = True
    res["url"] = (r or {}).get("html_url", "")
    return res


def sync_check_run(api, repo: str, head_sha: str, findings: List[Any], fail_on: str = "none",
                   summary_md: str = "") -> str:
    """`ProCodeWave` Check Run 생성. checks:write 가 없으면(403/404) 조용히 건너뜀."""
    fail_on = (fail_on or "none").lower()
    if fail_on == "findings":
        failing = len(findings)
    elif fail_on in SEVERITY_ORDER:
        t = SEVERITY_ORDER.index(fail_on)
        failing = sum(1 for f in findings if SEVERITY_ORDER.index((f.severity or "info").lower()) >= t)
    else:
        failing = 0
    conclusion = "failure" if failing else ("success" if not findings else "neutral")
    data = {"name": "ProCodeWave", "head_sha": head_sha, "status": "completed", "conclusion": conclusion,
            "output": {"title": f"ProCodeWave: {len(findings)}건",
                       "summary": (summary_md or f"지적 {len(findings)}건")[:60000]}}
    try:
        api("POST", f"/repos/{repo}/check-runs", data)
    except RuntimeError as e:
        if getattr(e, "code", None) in (403, 404):
            return ""
        raise
    return conclusion
