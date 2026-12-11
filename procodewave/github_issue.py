"""기본 브랜치 push > 코드 리뷰 이슈"""
import os
import re
import sys
from typing import Any, Dict, Optional, Tuple
from procodewave.github_context import ZERO_SHA, _append_file, _git
from procodewave.github_core import _commit_meta, _core_review_dict, _core_run, _publish_extras, run_review
from procodewave.github_api import _paginate, make_api, truncate_body


ISSUE_NO = re.compile(r"#(\d+)")


def parse_issue_number(*texts: str) -> Optional[int]:
    """브랜치명 → 커밋 제목 순으로 첫 `#123` 의 번호."""
    for t in texts:
        m = ISSUE_NO.search(t or "")
        if m:
            return int(m.group(1))
    return None


def build_review_issue(meta: Dict[str, Any], review: Dict[str, Any],
                        linked_issue: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """코드 리뷰 이슈의 (제목, 본문). meta: repo, branch, sha, subject, author,
    email, login, clone_url, changed_files."""
    d, s = int(review.get("defect_count", 0)), int(review.get("security_count", 0))
    n = d + s
    repo, sha = meta.get("repo", ""), meta.get("sha", "")
    subject = (meta.get("subject") or "").splitlines()[0] if meta.get("subject") else ""
    name = repo.split("/")[-1]
    counts = [f"{label} {count}건" for label, count in (("결함", d), ("보안 주의", s)) if count]
    suffix = f"({', '.join(counts)})" if n else "(특이 결함 없음)"
    title = f"[{name}][{sha[:11]}] {subject} {suffix}"
    clone = meta.get("clone_url") or f"https://github.com/{repo}.git"
    lines = [f"- **저장소**: `{name}` (`{clone}`)", "",
             f"- **브랜치 / 커밋**: `{meta.get('branch', '')}` / `{sha}`", ""]
    if linked_issue and linked_issue.get("number"):
        t = linked_issue.get("title") or ""
        lines += [f"- **연결된 원본 일감**: #{linked_issue['number']}" + (f" ({t})" if t else ""), ""]
    author = f"{meta.get('author', '')} <{meta.get('email', '')}>"
    login = meta.get("login") or ""
    lines += [f"- **커밋 작성자**: {author}" + (f" (할당 대상: `{login}`)" if login else ""), ""]
    if n:
        lines.append(f"- **검토 판정**: 기능 결함·사이드이펙트 **{d}건**, 보안 주의 **{s}건**")
    else:
        lines.append("- **검토 판정**: **특이 결함 없음**")
    lines += ["", "---", "", f"# 커밋 `{sha}` 사이드이펙트 및 결함 분석 리포트", "",
              (review.get("markdown") or "").strip(), ""]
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
                    print(f"[procodewave] 이미 존재: {it.get('html_url', '')} 생략")
                    return 0
        except RuntimeError as e:
            print(f"[procodewave] 중복 조회 실패(무시): {e}", file=sys.stderr)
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
        print("[procodewave] 결함 없음: Issue 생성 생략")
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
        print("[procodewave] GITHUB_TOKEN/GITHUB_REPOSITORY 없음: 게시 생략 (step summary 만 기록)")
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
            print(f"::notice::ProCodeWave: 쓰기 권한 없음. {e}")
            return 0
        print(f"[procodewave] 오류: {e}", file=sys.stderr)
        return 2
    url = (r or {}).get("html_url", "")
    print(f"[procodewave] 게시 완료: {url}")
    _append_file("GITHUB_OUTPUT", f"issue_url={url}")
    return 0
