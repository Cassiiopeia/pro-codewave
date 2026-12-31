"""GitHub integration: sticky PR comment or automatic code review issue (stdlib only)."""
import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from procodewave import i18n
from procodewave.i18n import t
from procodewave.core.settings import resolve_language
from procodewave import llm_api, llm_copilot
from procodewave.engine_table import API_ENGINE, ENGINES
from procodewave.github_api import MARKER, select_sticky, truncate_body, make_api, make_api_from_environment, _paginate, post_comment, post_issue  # noqa: F401
from procodewave.github_context import ZERO_SHA, PR_EVENTS, _git, _prev_ref, resolve_range, _append_file  # noqa: F401
from procodewave.github_core import _llm_key, run_review, _commit_meta, _core_available, _core_run, _core_review_dict, _publish_extras, run_check  # noqa: F401
from procodewave.github_issue import ISSUE_NO, parse_issue_number, build_review_issue, _run_review_issue  # noqa: F401


# hidden state of the sticky comment: `open` once it has reported findings, so wording never matters
_STATE_RE = re.compile(r"<!-- procodewave-state:(open|clean) -->")
# comments posted by 1.4.0 and earlier have no state marker and are Korean
_LEGACY_RESOLVED, _LEGACY_CLEAN = "(해결됨)", "지적 사항 없음"  # legacy-korean: matches old comments


def _state_marker(is_open: bool) -> str:
    return f"<!-- procodewave-state:{'open' if is_open else 'clean'} -->"


def _had_findings(previous_body: str) -> bool:
    found = _STATE_RE.search(previous_body)
    if found:
        return found.group(1) == "open"
    return _LEGACY_RESOLVED in previous_body or _LEGACY_CLEAN not in previous_body


def _write_step_outputs(a, res) -> None:
    """Step summary and the finding counts the workflow reads"""
    _append_file("GITHUB_STEP_SUMMARY", res.report_md)
    _append_file("GITHUB_OUTPUT", f"finding_count={len(res.findings)}")
    if a.fail_on == "findings":
        fail_count = len(res.findings)
    elif a.fail_on == "none":
        fail_count = 0
    else:
        fail_count = res.count(a.fail_on)
    _append_file("GITHUB_OUTPUT", f"fail_count={fail_count}")


def _had_findings_before(api, repo: str, number) -> bool:
    """Whether this PR already reported findings; one that never did is not marked resolved"""
    try:
        previous = select_sticky(_paginate(api, f"/repos/{repo}/issues/{number}/comments"))
    except RuntimeError:  # unreadable comments: claim nothing
        return False
    return bool(previous) and _had_findings(previous.get("body") or "")


def _run_core_pr(a, api, payload, repo, root, token, base: str, head: str) -> int:
    number = (payload.get("pull_request") or payload.get("issue") or {}).get("number")
    meta = {"repo": repo, "branch": os.environ.get("GITHUB_HEAD_REF", ""), "sha": head,
            "subject": (payload.get("pull_request") or {}).get("title", ""), "author": "",
            "changed_files": [x for x in _git(root, "diff", "--name-only", f"{base}..{head}").splitlines() if x]}
    res = _core_run(a, root, base, head, meta)
    _write_step_outputs(a, res)
    if not number:
        print(t("[procodewave] No PR number: comment skipped (step summary only)"))
        return 0
    if api is None and token and repo and not a.dry_run:
        api = make_api_from_environment(token)
    has_findings = bool(res.findings) or bool(res.llm and (res.llm.get("defect_count") or res.llm.get("security_count")))
    had_findings = api is not None and not has_findings and _had_findings_before(api, repo, number)
    # an incomplete run (an analyzer or the LLM failed) cannot claim the findings are resolved
    is_llm_failed = bool(res.llm) and not res.llm.get("llm_used")
    resolved = had_findings and not res.failed_analyzers and not is_llm_failed
    heading = t("## 🌊 ProCodeWave review (resolved)") if resolved else t("## 🌊 ProCodeWave review")
    state = _state_marker(has_findings or had_findings)
    body = truncate_body(f"{MARKER}\n{state}\n{heading}\n\n{res.report_md}", a.max_body_chars)
    if a.dry_run:
        print(t("[dry-run] PR #{number} comment:\n{body}", number=number, body=body))
        return 0
    if api is None:
        print(t("[procodewave] No GITHUB_TOKEN/GITHUB_REPOSITORY: not posted (step summary only)"))
        return 0
    try:
        url = post_comment(api, repo, int(number), body)
    except RuntimeError as e:
        if getattr(e, "code", None) == 403:
            print(t("::notice::ProCodeWave: no write permission (fork PR etc.). Using the step summary instead. {error}",
                    error=e))
            return 0
        print(t("[procodewave] Error: {error}", error=e), file=sys.stderr)
        return 2
    print(t("[procodewave] Posted: {url}", url=url))
    _append_file("GITHUB_OUTPUT", f"comment_url={url}")
    if a.llm_engine == llm_copilot.COPILOT_ENGINE and not llm_copilot.skip_reason():
        _post_copilot_notice_once(api, repo, int(number))
    _publish_extras(a, api, repo, res, head, int(number), root, base)
    return 0


# visible text, because the search that finds an earlier notice does not read HTML comments
_NOTICE_TAG = "procodewave-copilot-training-notice"


def _post_copilot_notice_once(api, repo: str, number: int) -> None:
    """One comment per repository, the first time Copilot is on. Unsure whether it was posted: stay silent"""
    try:
        here = _paginate(api, f"/repos/{repo}/issues/{number}/comments")
        if any(_NOTICE_TAG in (c.get("body") or "") for c in here):
            return
        found = api("GET", f'/search/issues?q=repo:{repo}+in:comments+%22{_NOTICE_TAG}%22&per_page=1')
        if (found or {}).get("total_count") != 0:
            return
        post = f"/repos/{repo}/issues/{number}/comments"
        api("POST", post, {"body": f"{llm_copilot.training_notice()}\n\n<sub>{_NOTICE_TAG}</sub>"})
    except RuntimeError as error:
        print(t("[procodewave] Extra output failed (ignored): {error}", error=error), file=sys.stderr)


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
    ap.add_argument("--llm-engine", default=API_ENGINE,
                    choices=[name for name, engine in ENGINES.items() if engine.is_available_in_action])
    ap.add_argument("--llm-model", default=os.environ.get("PROCODEWAVE_LLM_MODEL", ""))
    ap.add_argument("--llm-base-url", default=os.environ.get("PROCODEWAVE_LLM_BASE_URL", ""))
    ap.add_argument("--engine", choices=["auto", "core", "legacy"], default="auto")
    ap.add_argument("--profile", default="")
    ap.add_argument("--trust-repo-config", choices=["true", "false"], default="false")
    ap.add_argument("--sarif", choices=["true", "false"], default="false")
    ap.add_argument("--inline", choices=["true", "false"], default="true")
    ap.add_argument("--fail-on", default="none",
                    choices=["none", "findings", "info", "low", "medium", "high", "critical"])
    ap.add_argument("--lang", choices=i18n.available_languages(),
                    help="Output language (default: PROCODEWAVE_LANG, the `lang` setting, else en)")
    a = ap.parse_args(argv)

    root = os.environ.get("GITHUB_WORKSPACE") or os.getcwd()
    with i18n.use(resolve_language(a.lang, Path(root), a.profile or None)):
        return _report(a, api, check, root)


def _event_payload() -> Dict[str, Any]:
    ep = os.environ.get("GITHUB_EVENT_PATH")
    if ep and os.path.isfile(ep):
        with open(ep, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _report(a, api, check: Callable, root: str) -> int:
    """Event > review issue, PR comment, or legacy check report"""
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    payload = _event_payload()

    mode = a.mode
    if mode == "auto":
        mode = "comment" if event in PR_EVENTS else "issue"
    token = a.token or os.environ.get("GITHUB_TOKEN", "")
    is_core_engine = a.format != "legacy" and (a.engine == "core" or (a.engine == "auto" and _core_available()))
    if mode == "issue" and a.format == "review-issue":
        return _run_review_issue(a, api, check, payload, repo, root, token, is_core_engine)

    base, head = resolve_range(event, payload, root, a.base, a.head)
    print(f"[procodewave] event={event or '-'} range={base}..{head}")
    if _git(root, "diff", "--name-only", f"{base}..{head}") == "":
        print(t("[procodewave] No changes: nothing posted"))
        _append_file("GITHUB_OUTPUT", "finding_count=0")
        return 0
    if is_core_engine and mode == "comment":
        return _run_core_pr(a, api, payload, repo, root, token, base, head)
    return _post_check_report(a, api, check, mode, payload, repo, root, token, base, head)


def _llm_comment(a, payload, repo, root, base: str, head: str, md: str, count: int) -> Tuple[str, str, int]:
    """Check report > LLM review: (markdown, heading, defect total)"""
    meta = {"repo": repo, "branch": os.environ.get("GITHUB_HEAD_REF", ""), "sha": head,
            "subject": (payload.get("pull_request") or {}).get("title", ""), "author": "",
            "changed_files": [x for x in _git(root, "diff", "--name-only", f"{base}..{head}").splitlines() if x]}
    rv = run_review(root, base, head, md, meta, a.llm_provider, a.llm_model, a.llm_base_url, count)
    total = int(rv.get("defect_count", 0)) + int(rv.get("security_count", 0))
    return rv.get("markdown") or md, t("## ProCodeWave review (defects: {count})", count=total), total


def _post_check_report(a, api, check: Callable, mode: str, payload, repo, root, token, base: str, head: str) -> int:
    """Legacy check: step summary > PR comment or issue"""
    report = check(root, base, head)
    count = int(report.get("finding_count", 0))
    from procodewave.analyzers.java_web.report import format_markdown_report
    md = format_markdown_report(report)
    _append_file("GITHUB_STEP_SUMMARY", md)
    _append_file("GITHUB_OUTPUT", f"finding_count={count}")

    footer = "\n\n---\n" + t("_Range: `{range}`_", range=f"{base[:12]}..{head[:12]}")
    heading = t("## ProCodeWave review (findings: {count})", count=count)
    total = count
    if mode == "comment" and llm_api.is_reachable(_llm_key(a.llm_provider), a.llm_base_url):
        md, heading, total = _llm_comment(a, payload, repo, root, base, head, md, count)

    if mode == "comment":
        number = (payload.get("pull_request") or payload.get("issue") or {}).get("number")
        if not number:
            print(t("[procodewave] No PR number: comment skipped (step summary only)"))
            return 0
        state = _state_marker(bool(count or total))
        body = truncate_body(f"{MARKER}\n{state}\n{heading}\n\n{md}{footer}", a.max_body_chars)
        if a.dry_run:
            print(t("[dry-run] PR #{number} comment:\n{body}", number=number, body=body))
            return 0
        return _publish(api, repo, token, lambda client: post_comment(client, repo, int(number), body), "comment_url")

    if count == 0 and a.issue_when == "findings":
        print(t("[procodewave] No findings: no issue created"))
        return 0
    title = t("[ProCodeWave] Code review: {repo} {range}", repo=repo, range=f"{base[:7]}..{head[:7]}")
    heading = t("## ProCodeWave review (findings: {count})", count=count)
    body = truncate_body(f"{heading}\n\n{md}{footer}", a.max_body_chars)
    if a.dry_run:
        print(f"[dry-run] Issue '{title}':\n{body}")
        return 0
    return _publish(api, repo, token, lambda client: post_issue(client, repo, title, body, a.label), "issue_url")


def _publish(api, repo, token, post: Callable, output_key: str) -> int:
    """Post to GitHub; missing token or no write permission is not a failure"""
    if api is None:
        if not token or not repo:
            print(t("[procodewave] No GITHUB_TOKEN/GITHUB_REPOSITORY: not posted (step summary only)"))
            return 0
        api = make_api_from_environment(token)
    try:
        url = post(api)
    except RuntimeError as e:
        if getattr(e, "code", None) == 403:
            print(t("::notice::ProCodeWave: no write permission (fork PR etc.). Using the step summary instead. {error}",
                    error=e))
            return 0
        print(t("[procodewave] Error: {error}", error=e), file=sys.stderr)
        return 2
    print(t("[procodewave] Posted: {url}", url=url))
    _append_file("GITHUB_OUTPUT", f"{output_key}={url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
