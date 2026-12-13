"""Default branch push > code review issue"""
import os
import re
import sys
from typing import Any, Dict, Optional, Tuple
from procodewave.i18n import N_, t
from procodewave.github_context import ZERO_SHA, _append_file, _git
from procodewave.github_core import _commit_meta, _core_review_dict, _core_run, _publish_extras, run_review
from procodewave.github_api import _paginate, make_api, truncate_body


ISSUE_NO = re.compile(r"#(\d+)")


def parse_issue_number(*texts: str) -> Optional[int]:
    """Number of the first `#123`, searching the branch name then the commit subject."""
    for t in texts:
        m = ISSUE_NO.search(t or "")
        if m:
            return int(m.group(1))
    return None


def build_review_issue(meta: Dict[str, Any], review: Dict[str, Any],
                        linked_issue: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """(title, body) of the code review issue. meta: repo, branch, sha, subject, author,
    email, login, clone_url, changed_files."""
    d, s = int(review.get("defect_count", 0)), int(review.get("security_count", 0))
    n = d + s
    repo, sha = meta.get("repo", ""), meta.get("sha", "")
    subject = (meta.get("subject") or "").splitlines()[0] if meta.get("subject") else ""
    name = repo.split("/")[-1]
    counts = [t(label, count=count) for label, count in
              ((N_("defects: {count}"), d), (N_("security concerns: {count}"), s)) if count]
    suffix = f"({', '.join(counts)})" if n else t("(no notable defects)")
    title = f"[{name}][{sha[:11]}] {subject} {suffix}"
    login = meta.get("login") or ""
    verdict = (t("Defects and side effects: **{defects}** · Security concerns: **{security}**", defects=d, security=s)
               if n else t("**No notable defects**"))
    rows = [(t("Commit"), f"`{sha}`"), (t("Branch"), f"`{meta.get('branch', '')}`"),
            (t("Author"), f"`{login}`" if login else meta.get("author", ""))]
    if linked_issue and linked_issue.get("number"):
        rows.append((t("Related issue"), f"#{linked_issue['number']} {linked_issue.get('title') or ''}".strip()))
    # the author email is never written into a public issue
    # risk first, commit details below
    lines = [verdict, "", (review.get("markdown") or "").strip(), "", "---", "",
             t("| Item | Detail |"), "|:--|:--|"] + [f"| {key} | {value} |" for key, value in rows] + [""]
    return title, "\n".join(lines)


def _run_review_issue(a, api, check, payload, repo, root, token, core: bool = False) -> int:
    sha = a.head or (payload.get("head_commit") or {}).get("id") or payload.get("after") or "HEAD"
    if ZERO_SHA.match(sha):
        sha = "HEAD"
    sha = _git(root, "rev-parse", sha) or sha
    base = a.base or _git(root, "rev-parse", f"{sha}^1") or "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    if api is None and token and repo and not a.dry_run:
        api = make_api(token, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    meta = _commit_meta(root, repo, sha, payload, api)
    name = repo.split("/")[-1]
    prefix = f"[{name}][{sha[:11]}]"
    if api is not None:
        try:
            for it in _paginate(api, f"/repos/{repo}/issues?state=all&labels=code-review"):
                if (it.get("title") or "").startswith(prefix) and "pull_request" not in it:
                    print(t("[procodewave] Already exists: {url}; skipped", url=it.get("html_url", "")))
                    return 0
        except RuntimeError as e:
            print(t("[procodewave] Duplicate lookup failed (ignored): {error}", error=e), file=sys.stderr)
    if core:
        res = _core_run(a, root, base, sha, meta)
        md = res.report_md
        _append_file("GITHUB_STEP_SUMMARY", md)
        review = _core_review_dict(res)
        _publish_extras(a, api, repo, res, sha, None, root, base)
    else:
        report = check(root, base, sha)
        count = int(report.get("finding_count", 0))
        from procodewave.analyzers.java_web.report import format_markdown_report
        md = format_markdown_report(report)
        _append_file("GITHUB_STEP_SUMMARY", md)
        review = run_review(root, base, sha, md, meta, a.llm_provider, a.llm_model, a.llm_base_url, count)
    n = int(review.get("defect_count", 0)) + int(review.get("security_count", 0))
    _append_file("GITHUB_OUTPUT", f"finding_count={n}")
    if core:
        _append_file("GITHUB_OUTPUT", f"fail_count={res.count(a.fail_on) if a.fail_on not in ('none', 'findings') else (n if a.fail_on == 'findings' else 0)}")
    if n == 0 and a.issue_when == "findings":
        print(t("[procodewave] No defects: no issue created"))
        return 0
    linked = None
    num = parse_issue_number(meta["branch"], meta["subject"])
    if num and api is not None:
        try:
            linked = {"number": num, "title": (api("GET", f"/repos/{repo}/issues/{num}") or {}).get("title", "")}
        except Exception:
            linked = {"number": num, "title": ""}
    elif num:
        linked = {"number": num, "title": ""}
    title, body = build_review_issue(meta, review, linked)
    body = truncate_body(body, a.max_body_chars)
    if a.dry_run:
        print(f"[dry-run] Issue '{title}':\n{body}")
        return 0
    if api is None:
        print(t("[procodewave] No GITHUB_TOKEN/GITHUB_REPOSITORY: not posted (step summary only)"))
        return 0
    labels = ["code-review"] + (["defects"] if n else [])
    try:
        for lb in labels:
            try:
                api("POST", f"/repos/{repo}/labels", {"name": lb, "color": "d93f0b" if lb == "defects" else "0e8a16"})
            except RuntimeError as e:
                if getattr(e, "code", None) != 422:
                    raise
        data = {"title": title, "body": body, "labels": labels}
        if meta["login"]:
            data["assignees"] = [meta["login"]]
        try:
            r = api("POST", f"/repos/{repo}/issues", data)
        except RuntimeError as e:
            if getattr(e, "code", None) != 422 or "assignees" not in data:
                raise
            data.pop("assignees")
            r = api("POST", f"/repos/{repo}/issues", data)
    except RuntimeError as e:
        if getattr(e, "code", None) == 403:
            print(t("::notice::ProCodeWave: no write permission. {error}", error=e))
            return 0
        print(t("[procodewave] Error: {error}", error=e), file=sys.stderr)
        return 2
    url = (r or {}).get("html_url", "")
    print(t("[procodewave] Posted: {url}", url=url))
    _append_file("GITHUB_OUTPUT", f"issue_url={url}")
    return 0
