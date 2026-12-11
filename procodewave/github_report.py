"""GitHub 연동: PR 코멘트(sticky) 또는 코드리뷰 Issue 자동 생성 (stdlib only)."""
import argparse
import json
import os
import sys
from typing import Any, Callable, Dict, List, Optional
from procodewave.github_api import MARKER, select_sticky, truncate_body, make_api, _paginate, post_comment, post_issue  # noqa: F401
from procodewave.github_context import ZERO_SHA, PR_EVENTS, _git, _prev_ref, resolve_range, _append_file  # noqa: F401
from procodewave.github_core import _llm_key, run_review, _commit_meta, _core_available, _core_run, _core_review_dict, _publish_extras, run_check  # noqa: F401
from procodewave.github_issue import ISSUE_NO, parse_issue_number, build_review_issue, _run_review_issue  # noqa: F401


def _run_core_pr(a, api, payload, repo, root, token, base: str, head: str) -> int:
    number = (payload.get("pull_request") or payload.get("issue") or {}).get("number")
    meta = {"repo": repo, "branch": os.environ.get("GITHUB_HEAD_REF", ""), "sha": head,
            "subject": (payload.get("pull_request") or {}).get("title", ""), "author": "",
            "changed_files": [x for x in _git(root, "diff", "--name-only", f"{base}..{head}").splitlines() if x]}
    res = _core_run(a, root, base, head, meta)
    n = len(res.findings)
    _append_file("GITHUB_STEP_SUMMARY", res.report_md)
    _append_file("GITHUB_OUTPUT", f"finding_count={n}")
    if a.fail_on == "findings":
        fc = n
    elif a.fail_on == "none":
        fc = 0
    else:
        fc = res.count(a.fail_on)
    _append_file("GITHUB_OUTPUT", f"fail_count={fc}")
    notes = "".join(f"\n> ℹ️ {x}" for x in res.notes)
    footer = f"\n\n---\n_범위: `{base[:12]}..{head[:12]}` · 프로파일: `{res.profile_name}`_"
    if not number:
        print("[procodewave] PR 번호를 찾을 수 없어 코멘트 생략 (step summary 만 기록)")
        return 0
    if api is None and token and repo and not a.dry_run:
        api = make_api(token, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    resolved = False
    if api is not None and n == 0:
        try:
            prev = select_sticky(_paginate(api, f"/repos/{repo}/issues/{number}/comments"))
            lines = ((prev or {}).get("body") or "").splitlines()
            resolved = bool(prev) and not (len(lines) > 1 and "결함 0건" in lines[1])
        except (RuntimeError, IndexError):
            resolved = False
    heading = f"## ProCodeWave 리뷰 (결함 {n}건{'(해결됨)' if resolved else ''})"
    body = truncate_body(f"{MARKER}\n{heading}{notes}\n\n{res.report_md}{footer}", a.max_body_chars)
    if a.dry_run:
        print(f"[dry-run] PR #{number} 코멘트:\n{body}")
        return 0
    if api is None:
        print("[procodewave] GITHUB_TOKEN/GITHUB_REPOSITORY 없음: 게시 생략 (step summary 만 기록)")
        return 0
    try:
        url = post_comment(api, repo, int(number), body)
    except RuntimeError as e:
        if getattr(e, "code", None) == 403:
            print(f"::notice::ProCodeWave: 쓰기 권한 없음(포크 PR 등). step summary 로 대체합니다. {e}")
            return 0
        print(f"[procodewave] 오류: {e}", file=sys.stderr)
        return 2
    print(f"[procodewave] 게시 완료: {url}")
    _append_file("GITHUB_OUTPUT", f"comment_url={url}")
    _publish_extras(a, api, repo, res, head, int(number), root, base)
    return 0


def main(argv: Optional[List[str]] = None, api=None, check: Callable = run_check) -> int:
    ap = argparse.ArgumentParser(prog="procodewave.github_report")
    ap.add_argument("--mode", choices=["auto", "comment", "issue"], default="auto")
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--issue-when", choices=["findings", "always"], default="findings")
    ap.add_argument("--label", default="procodewave")
    ap.add_argument("--token")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-body-chars", type=int, default=60000)
    ap.add_argument("--format", choices=["review-issue", "legacy"], default="review-issue")
    ap.add_argument("--llm-provider", default=os.environ.get("PROCODEWAVE_LLM_PROVIDER") or "anthropic")
    ap.add_argument("--llm-model", default=os.environ.get("PROCODEWAVE_LLM_MODEL", ""))
    ap.add_argument("--llm-base-url", default=os.environ.get("PROCODEWAVE_LLM_BASE_URL", ""))
    ap.add_argument("--engine", choices=["auto", "core", "legacy"], default="auto")
    ap.add_argument("--profile", default="")
    ap.add_argument("--sarif", choices=["true", "false"], default="false")
    ap.add_argument("--inline", choices=["true", "false"], default="true")
    ap.add_argument("--fail-on", default="none",
                    choices=["none", "findings", "info", "low", "medium", "high", "critical"])
    a = ap.parse_args(argv)

    event = os.environ.get("GITHUB_EVENT_NAME", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    root = os.environ.get("GITHUB_WORKSPACE") or os.getcwd()
    payload: Dict[str, Any] = {}
    ep = os.environ.get("GITHUB_EVENT_PATH")
    if ep and os.path.isfile(ep):
        with open(ep, encoding="utf-8") as f:
            payload = json.load(f)

    mode = a.mode
    if mode == "auto":
        mode = "comment" if event in PR_EVENTS else "issue"
    token = a.token or os.environ.get("GITHUB_TOKEN", "")
    core = a.format != "legacy" and (a.engine == "core" or (a.engine == "auto" and _core_available()))
    if mode == "issue" and a.format == "review-issue":
        return _run_review_issue(a, api, check, payload, repo, root, token, core)

    base, head = resolve_range(event, payload, root, a.base, a.head)
    print(f"[procodewave] event={event or '-'} range={base}..{head}")
    if _git(root, "diff", "--name-only", f"{base}..{head}") == "":
        print("[procodewave] 변경 사항 없음: 게시 생략")
        _append_file("GITHUB_OUTPUT", "finding_count=0")
        return 0
    if core and mode == "comment":
        return _run_core_pr(a, api, payload, repo, root, token, base, head)

    report = check(root, base, head)
    count = int(report.get("finding_count", 0))
    from procodewave.analyzers.java_web.report import format_markdown_report
    md = format_markdown_report(report)
    _append_file("GITHUB_STEP_SUMMARY", md)
    _append_file("GITHUB_OUTPUT", f"finding_count={count}")

    footer = f"\n\n---\n_범위: `{base[:12]}..{head[:12]}`_"
    heading = f"## ProCodeWave 리뷰 ({count}건)"
    if mode == "comment" and _llm_key(a.llm_provider):
        meta = {"repo": repo, "branch": os.environ.get("GITHUB_HEAD_REF", ""), "sha": head,
                "subject": (payload.get("pull_request") or {}).get("title", ""), "author": "",
                "changed_files": [x for x in _git(root, "diff", "--name-only", f"{base}..{head}").splitlines() if x]}
        rv = run_review(root, base, head, md, meta, a.llm_provider, a.llm_model, a.llm_base_url, count)
        md = rv.get("markdown") or md
        heading = f"## ProCodeWave 리뷰 (결함 {int(rv.get('defect_count', 0)) + int(rv.get('security_count', 0))}건)"

    if mode == "comment":
        number = (payload.get("pull_request") or payload.get("issue") or {}).get("number")
        if not number:
            print("[procodewave] PR 번호를 찾을 수 없어 코멘트 생략 (step summary 만 기록)")
            return 0
        body = truncate_body(f"{MARKER}\n{heading}\n\n{md}{footer}", a.max_body_chars)
        if a.dry_run:
            print(f"[dry-run] PR #{number} 코멘트:\n{body}")
            return 0
        target = lambda ap_: post_comment(ap_, repo, int(number), body)
        out_key = "comment_url"
    else:
        if count == 0 and a.issue_when == "findings":
            print("[procodewave] 지적 사항 없음: Issue 생성 생략")
            return 0
        title = f"[ProCodeWave] 코드리뷰: {repo} {base[:7]}..{head[:7]}"
        body = truncate_body(f"## ProCodeWave 리뷰 ({count}건)\n\n{md}{footer}", a.max_body_chars)
        if a.dry_run:
            print(f"[dry-run] Issue '{title}':\n{body}")
            return 0
        target = lambda ap_: post_issue(ap_, repo, title, body, a.label)
        out_key = "issue_url"

    if api is None:
        if not token or not repo:
            print("[procodewave] GITHUB_TOKEN/GITHUB_REPOSITORY 없음: 게시 생략 (step summary 만 기록)")
            return 0
        api = make_api(token, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    try:
        url = target(api)
    except RuntimeError as e:
        if getattr(e, "code", None) == 403:
            print(f"::notice::ProCodeWave: 쓰기 권한 없음(포크 PR 등). step summary 로 대체합니다. {e}")
            return 0
        print(f"[procodewave] 오류: {e}", file=sys.stderr)
        return 2
    print(f"[procodewave] 게시 완료: {url}")
    _append_file("GITHUB_OUTPUT", f"{out_key}={url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
