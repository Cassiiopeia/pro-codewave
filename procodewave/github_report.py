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

MARKER = "<!-- procodewave-review -->"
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
                     "User-Agent": "procodewave", "X-GitHub-Api-Version": "2022-11-28",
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
                                               "description": "ProCodeWave automated review"})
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


def _llm_key(provider: str) -> str:
    k = os.environ.get("PROCODEWAVE_LLM_API_KEY", "")
    if k:
        return k
    return os.environ.get("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "")


def run_review(root: str, base: str, head: str, md: str, meta: Dict[str, Any],
               provider: str, model: str, base_url: str, count: int) -> Dict[str, Any]:
    """API 키가 있으면 LLM 리뷰, 없으면 정적 결과만."""
    key = _llm_key(provider)
    if not key:
        return {"markdown": md, "defect_count": count, "security_count": 0, "llm_used": False}
    from pathlib import Path
    from procodewave.git_ops import get_range_diff_text
    from procodewave.llm_review import review_commit
    diff = get_range_diff_text(Path(root), base, head)
    return review_commit(diff, md, meta, provider=provider, model=model, api_key=key,
                         base_url=base_url)


def _commit_meta(root: str, repo: str, sha: str, payload: Dict[str, Any], api) -> Dict[str, Any]:
    fmt = _git(root, "log", "-1", "--format=%an%x00%ae%x00%s", sha).split("\0")
    fmt += [""] * (3 - len(fmt))
    hc = payload.get("head_commit") or {}
    login = ((hc.get("author") or {}).get("username") or (payload.get("pusher") or {}).get("name")
             or "")
    if not login and api is not None:
        try:
            login = ((api("GET", f"/repos/{repo}/commits/{sha}") or {}).get("author") or {}).get("login", "")
        except Exception:
            login = ""
    clone = (payload.get("repository") or {}).get("clone_url") or f"https://github.com/{repo}.git"
    files = [x for x in _git(root, "diff", "--name-only", f"{sha}^1", sha).splitlines() if x]
    return {"repo": repo, "branch": os.environ.get("GITHUB_REF_NAME", ""), "sha": sha,
            "subject": fmt[2], "author": fmt[0], "email": fmt[1], "login": login,
            "clone_url": clone, "changed_files": files}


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


def _core_available() -> bool:
    try:
        import procodewave.core.pipeline  # noqa: F401
        return True
    except ImportError:
        return False


def _core_run(a, root: str, base: str, head: str, meta: Dict[str, Any]):
    from pathlib import Path
    from procodewave.core.pipeline import run_review as core_review
    key = _llm_key(a.llm_provider)
    opts = {"provider": a.llm_provider, "model": a.llm_model, "api_key": key,
            "base_url": a.llm_base_url} if key else None
    return core_review(Path(root), base, head, profile_path=a.profile or None,
                       use_llm=bool(key), llm_opts=opts, meta=meta)


def _core_review_dict(res) -> Dict[str, Any]:
    if res.llm:
        return {"markdown": res.report_md, "defect_count": res.llm.get("defect_count", 0),
                "security_count": res.llm.get("security_count", 0), "llm_used": True}
    sec = sum(1 for f in res.findings if f.category == "security")
    return {"markdown": res.report_md, "defect_count": len(res.findings) - sec,
            "security_count": sec, "llm_used": False}


def _publish_extras(a, api, repo: str, res, head: str, pr_number: Optional[int], root: str,
                    base: str) -> None:
    """SARIF 업로드 / 인라인 리뷰 / Check Run. 권한 없음은 노트만 남기고 계속."""
    if api is None or a.dry_run:
        return
    from procodewave import github_sinks as sinks
    ref = os.environ.get("GITHUB_REF", "")
    sha = os.environ.get("GITHUB_SHA") or head
    try:
        if a.sarif == "true":
            print(f"[procodewave] {sinks.upload_sarif(api, repo, sha, ref, res.to_sarif())}")
        if pr_number and a.inline == "true" and res.findings:
            from pathlib import Path
            from procodewave.git_ops import get_range_diff_text
            diff = get_range_diff_text(Path(root), base, head)
            r = sinks.post_pr_review(api, repo, pr_number, head, res.findings, diff,
                                     f"ProCodeWave 인라인 리뷰 ({len(res.findings)}건)")
            print(f"[procodewave] 인라인 {r['inline']}건, 중복 {r['duplicates']}건, 요약 이관 {len(r['overflow'])}건")
        if pr_number:
            c = sinks.sync_check_run(api, repo, head, res.findings, a.fail_on)
            if c:
                print(f"[procodewave] check run: {c}")
    except RuntimeError as e:
        print(f"[procodewave] 부가 싱크 실패(무시): {e}", file=sys.stderr)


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


def run_check(repo_root: str, base: str, head: str) -> Dict[str, Any]:
    r = subprocess.run([sys.executable, "-m", "procodewave", "check", "--repo-path", repo_root,
                        "--base", base, "--head", head, "--json"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode not in (0, 1):
        raise RuntimeError(f"pro-codewave check 실패 (rc={r.returncode}): {r.stderr[-1000:]}")
    out = r.stdout
    try:
        return json.loads(out)
    except ValueError:
        i = out.find("{")
        if i < 0:
            raise RuntimeError(f"procodewave JSON 파싱 실패: {r.stderr[-500:]}")
        return json.loads(out[i:])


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
