"""Actions event > range to check, step outputs"""
import os
import re
import subprocess
from typing import Any, Dict, Optional, Tuple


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
    """The tag before head, else head~1, else the root commit."""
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


def _append_file(env_key: str, text: str) -> None:
    p = os.environ.get(env_key)
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") else text + "\n")
