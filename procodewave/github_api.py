"""GitHub REST calls, sticky comment, issue posting"""
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from procodewave.core.redact import mask_patterns
from procodewave.i18n import t


MARKER = "<!-- procodewave-review -->"
# Used when GITHUB_API_URL is unset (GitHub Enterprise sets it)
DEFAULT_GITHUB_API_URL = "https://api.github.com"


def select_sticky(comments: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for c in comments:
        if MARKER in (c.get("body") or ""):
            return c
    return None


def truncate_body(body: str, limit: int) -> str:
    if len(body) <= limit:
        return body
    note = t("\n\n> ⚠️ The report is too long; only part of it is shown (report truncated).")
    return body[: max(0, limit - len(note))] + note


def make_api_from_environment(token: str) -> Callable[..., Any]:
    return make_api(token, os.environ.get("GITHUB_API_URL", DEFAULT_GITHUB_API_URL))


def _without_secrets(data: Any, key: str = "") -> Any:
    """Last check before anything is posted; the compressed SARIF blob is built from cleaned findings"""
    if isinstance(data, str):
        return data if key == "sarif" else mask_patterns(data)
    if isinstance(data, list):
        return [_without_secrets(item) for item in data]
    if isinstance(data, dict):
        return {name: _without_secrets(value, name) for name, value in data.items()}
    return data


def make_api(token: str, api_url: str) -> Callable[..., Any]:
    def api(method: str, path: str, data: Optional[dict] = None) -> Any:
        data = _without_secrets(data)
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
