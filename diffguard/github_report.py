"""GitHub 연동: PR 코멘트(sticky) 또는 코드리뷰 Issue 자동 생성 (stdlib only)."""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

MARKER = "<!-- diffguard-review -->"
ZERO_SHA = re.compile(r"^0+$")
PR_EVENTS = ("pull_request", "pull_request_target")


def _git(repo_root: str, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", repo_root, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _prev_ref(repo_root: str, head: str) -> str:
    """head 직전 태그, 없으면 head~1, 없으면 루트 커밋."""
    tag = _git(repo_root, "describe", "--tags", "--abbrev=0", f"{head}^")
    if tag:
        return tag
    if _git(repo_root, "rev-parse", "--verify", "-q", f"{head}~1"):
        return f"{head}~1"
    roots = _git(repo_root, "rev-list", "--max-parents=0", head).splitlines()
    return roots[0] if roots else head


def resolve_range(event_name: str, payload: Dict[str, Any], repo_root: str,
                  base_override: Optional[str] = None,
                  head_override: Optional[str] = None) -> Tuple[str, str]:
    base, head = base_override or "", head_override or ""
    payload = payload or {}
    if not (base and head):
        if event_name in PR_EVENTS:
            pr = payload.get("pull_request", {})
            base = base or pr.get("base", {}).get("sha", "")
            head = head or pr.get("head", {}).get("sha", "")
        elif event_name == "push":
            b = payload.get("before", "")
            head = head or payload.get("after", "") or "HEAD"
            if not base:
                base = _prev_ref(repo_root, head) if (not b or ZERO_SHA.match(b)) else b
        elif event_name == "release":
            rel = payload.get("release", {})
            head = head or rel.get("tag_name") or rel.get("target_commitish") or "HEAD"
        elif event_name in ("deployment", "deployment_status"):
            head = head or payload.get("deployment", {}).get("sha", "") or "HEAD"
        head = head or "HEAD"
        base = base or _prev_ref(repo_root, head)
    return base, head


def select_sticky(comments: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for c in comments:
        if MARKER in (c.get("body") or ""):
            return c
    return None


def truncate_body(body: str, limit: int) -> str:
    if len(body) <= limit:
        return body
    note = "\n\n> ⚠️ 리포트가 길어 일부만 표시됩니다 (report truncated)."
    return body[: max(0, limit - len(note))] + note


def make_api(token: str, api_url: str) -> Callable[..., Any]:
    def api(method: str, path: str, data: Optional[dict] = None) -> Any:
        req = urllib.request.Request(
            api_url.rstrip("/") + path, method=method,
            data=json.dumps(data).encode("utf-8") if data is not None else None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "User-Agent": "diffguard", "X-GitHub-Api-Version": "2022-11-28",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            err = RuntimeError(f"GitHub API {method} {path} -> {e.code}: {detail}")
            err.code = e.code  # type: ignore[attr-defined]
            raise err
    return api


def _paginate(api, path: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, 51):
        items = api("GET", f"{path}{sep}per_page=100&page={page}") or []
        out.extend(items)
        if len(items) < 100:
            break
    return out


def post_comment(api, repo: str, number: int, body: str) -> str:
    existing = select_sticky(_paginate(api, f"/repos/{repo}/issues/{number}/comments"))
    if existing:
        r = api("PATCH", f"/repos/{repo}/issues/comments/{existing['id']}", {"body": body})
    else:
        r = api("POST", f"/repos/{repo}/issues/{number}/comments", {"body": body})
    return (r or {}).get("html_url", "")


def post_issue(api, repo: str, title: str, body: str, label: str) -> str:
    try:
        api("POST", f"/repos/{repo}/labels", {"name": label, "color": "d93f0b",
                                               "description": "DiffGuard automated review"})
    except RuntimeError as e:
        if getattr(e, "code", None) != 422:
            raise
    from urllib.parse import quote
    issues = api("GET", f"/repos/{repo}/issues?state=open&labels={quote(label)}&per_page=100") or []
    for it in issues:
        if it.get("title") == title and "pull_request" not in it:
            r = api("POST", f"/repos/{repo}/issues/{it['number']}/comments", {"body": body})
            return (r or {}).get("html_url", it.get("html_url", ""))
    r = api("POST", f"/repos/{repo}/issues", {"title": title, "body": body, "labels": [label]})
    return (r or {}).get("html_url", "")


def _append_file(env_key: str, text: str) -> None:
    p = os.environ.get(env_key)
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") else text + "\n")


def run_check(repo_root: str, base: str, head: str) -> Dict[str, Any]:
    r = subprocess.run([sys.executable, "-m", "diffguard", "check", "--repo-path", repo_root,
                        "--base", base, "--head", head, "--json"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode not in (0, 1):
        raise RuntimeError(f"diffguard check 실패 (rc={r.returncode}): {r.stderr[-1000:]}")
    out = r.stdout
    try:
        return json.loads(out)
    except ValueError:
        i = out.find("{")
        if i < 0:
            raise RuntimeError(f"diffguard JSON 파싱 실패: {r.stderr[-500:]}")
        return json.loads(out[i:])


def main(argv: Optional[List[str]] = None, api=None, check: Callable = run_check) -> int:
    ap = argparse.ArgumentParser(prog="diffguard.github_report")
    ap.add_argument("--mode", choices=["auto", "comment", "issue"], default="auto")
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--issue-when", choices=["findings", "always"], default="findings")
    ap.add_argument("--label", default="diffguard")
    ap.add_argument("--token")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-body-chars", type=int, default=60000)
    a = ap.parse_args(argv)

    event = os.environ.get("GITHUB_EVENT_NAME", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    root = os.environ.get("GITHUB_WORKSPACE") or os.getcwd()
    payload: Dict[str, Any] = {}
    ep = os.environ.get("GITHUB_EVENT_PATH")
    if ep and os.path.isfile(ep):
        with open(ep, encoding="utf-8") as f:
            payload = json.load(f)

    base, head = resolve_range(event, payload, root, a.base, a.head)
    print(f"[diffguard] event={event or '-'} range={base}..{head}")
    if _git(root, "diff", "--name-only", f"{base}..{head}") == "":
        print("[diffguard] 변경 사항 없음: 게시 생략")
        _append_file("GITHUB_OUTPUT", "finding_count=0")
        return 0

    report = check(root, base, head)
    count = int(report.get("finding_count", 0))
    from diffguard.static_analyzer import format_markdown_report
    md = format_markdown_report(report)
    _append_file("GITHUB_STEP_SUMMARY", md)
    _append_file("GITHUB_OUTPUT", f"finding_count={count}")

    mode = a.mode
    if mode == "auto":
        mode = "comment" if event in PR_EVENTS else "issue"
    footer = f"\n\n---\n_범위: `{base[:12]}..{head[:12]}`_"
    token = a.token or os.environ.get("GITHUB_TOKEN", "")

    if mode == "comment":
        number = (payload.get("pull_request") or payload.get("issue") or {}).get("number")
        if not number:
            print("[diffguard] PR 번호를 찾을 수 없어 코멘트 생략 (step summary 만 기록)")
            return 0
        body = truncate_body(f"{MARKER}\n## DiffGuard 리뷰 ({count}건)\n\n{md}{footer}", a.max_body_chars)
        if a.dry_run:
            print(f"[dry-run] PR #{number} 코멘트:\n{body}")
            return 0
        target = lambda ap_: post_comment(ap_, repo, int(number), body)
        out_key = "comment_url"
    else:
        if count == 0 and a.issue_when == "findings":
            print("[diffguard] 지적 사항 없음: Issue 생성 생략")
            return 0
        title = f"[DiffGuard] 코드리뷰: {repo} {base[:7]}..{head[:7]}"
        body = truncate_body(f"## DiffGuard 리뷰 ({count}건)\n\n{md}{footer}", a.max_body_chars)
        if a.dry_run:
            print(f"[dry-run] Issue '{title}':\n{body}")
            return 0
        target = lambda ap_: post_issue(ap_, repo, title, body, a.label)
        out_key = "issue_url"

    if api is None:
        if not token or not repo:
            print("[diffguard] GITHUB_TOKEN/GITHUB_REPOSITORY 없음: 게시 생략 (step summary 만 기록)")
            return 0
        api = make_api(token, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    try:
        url = target(api)
    except RuntimeError as e:
        if getattr(e, "code", None) == 403:
            print(f"::notice::DiffGuard: 쓰기 권한 없음(포크 PR 등). step summary 로 대체합니다. {e}")
            return 0
        print(f"[diffguard] 오류: {e}", file=sys.stderr)
        return 2
    print(f"[diffguard] 게시 완료: {url}")
    _append_file("GITHUB_OUTPUT", f"{out_key}={url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
