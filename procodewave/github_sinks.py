"""GitHub outputs: SARIF upload, PR inline review, Check Run (stdlib only).

`api(method, path, data=None)` is injectable and raises a RuntimeError with a `.code` attribute on failure
(see `github_report.make_api`).
"""
import base64
import gzip
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Set

from procodewave.core.lines import split_lines
from procodewave.i18n import t

MAX_INLINE = 30
SEVERITY_ORDER = ["info", "low", "medium", "high", "critical"]
BADGES = {"critical": "🔴 CRITICAL", "high": "🟠 HIGH", "medium": "🟡 MEDIUM",
          "low": "🔵 LOW", "info": "⚪ INFO"}
MARKER_RE = re.compile(r"<!-- procodewave:(.*?) -->")
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def marker(f: Any) -> str:
    return f"<!-- procodewave:{f.rule_id}:{f.file}:{f.line} -->"


def parse_diff_lines(diff_text: str) -> Dict[str, Set[int]]:
    """unified diff -> {new file path: new-side line numbers that accept comments (added/context)}."""
    out: Dict[str, Set[int]] = {}
    cur: Optional[Set[int]] = None
    new_ln = 0
    in_hunk = False
    for line in split_lines(diff_text or ""):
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
            else:  # context line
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
    """Upload to Code Scanning. 403/404 (no GHAS etc.) returns a "skipped" note; other errors propagate."""
    raw = json.dumps(sarif, ensure_ascii=False).encode("utf-8")
    payload = {"commit_sha": commit_sha, "ref": ref,
               "sarif": base64.b64encode(gzip.compress(raw)).decode("ascii")}
    try:
        api("POST", f"/repos/{repo}/code-scanning/sarifs", payload)
    except RuntimeError as e:
        if getattr(e, "code", None) in (403, 404):
            return t("SARIF upload skipped: Code Scanning is unavailable "
                     "(private repositories need GitHub Advanced Security, or the security-events permission is missing)")
        raise
    return t("SARIF uploaded")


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
    """Only findings on lines in the diff become inline comments, the rest go into the review body.
    Duplicates are skipped on re-runs.

    Returns {posted, inline, duplicates, overflow(list[Finding]), url}.
    No review is posted without a new inline comment (the caller includes overflow in the summary)."""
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
    body = summary_md or t("ProCodeWave inline review")
    if overflow:
        body += "\n\n" + t("**Findings outside the diff or over the limit**") + "\n" + "\n".join(
            f"- `{o.file}:{o.line}` [{(o.severity or '').upper()}] {o.message} (`{o.rule_id}`)"
            for o in overflow[:50])
    r = api("POST", f"/repos/{repo}/pulls/{pr_number}/reviews",
            {"commit_id": commit_sha, "event": "COMMENT", "body": body, "comments": comments})
    res["posted"] = True
    res["url"] = (r or {}).get("html_url", "")
    return res


def sync_check_run(api, repo: str, head_sha: str, findings: List[Any], fail_on: str = "none",
                   summary_md: str = "") -> str:
    """Create the `ProCodeWave` Check Run. Skipped silently without checks:write (403/404)."""
    fail_on = (fail_on or "none").lower()
    if fail_on == "findings":
        failing = len(findings)
    elif fail_on in SEVERITY_ORDER:
        floor = SEVERITY_ORDER.index(fail_on)
        failing = sum(1 for f in findings if SEVERITY_ORDER.index((f.severity or "info").lower()) >= floor)
    else:
        failing = 0
    conclusion = "failure" if failing else ("success" if not findings else "neutral")
    data = {"name": "ProCodeWave", "head_sha": head_sha, "status": "completed", "conclusion": conclusion,
            "output": {"title": t("ProCodeWave: findings {count}", count=len(findings)),
                       "summary": (summary_md or t("Findings: {count}", count=len(findings)))[:60000]}}
    try:
        api("POST", f"/repos/{repo}/check-runs", data)
    except RuntimeError as e:
        if getattr(e, "code", None) in (403, 404):
            return ""
        raise
    return conclusion
