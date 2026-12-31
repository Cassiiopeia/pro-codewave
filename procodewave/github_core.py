"""Run the review core and LLM, publish the results (SARIF, inline)"""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional
from procodewave.core.trust import environment_for_tools
from procodewave.i18n import get_language, t
from procodewave import llm_api
from procodewave.engine_table import API_ENGINE, COPILOT_ENGINE
from procodewave.github_context import _git


def _llm_key(provider: str) -> str:
    k = os.environ.get("PROCODEWAVE_LLM_API_KEY", "")
    if k:
        return k
    return os.environ.get("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "")


def run_review(root: str, base: str, head: str, md: str, meta: Dict[str, Any],
               provider: str, model: str, base_url: str, count: int) -> Dict[str, Any]:
    """LLM review with an API key or a server address, static results only without either."""
    key = _llm_key(provider)
    if not llm_api.is_reachable(key, base_url):
        return {"markdown": md, "defect_count": count, "security_count": 0, "llm_used": False}
    from pathlib import Path
    from procodewave.diff_reader import get_range_diff_text
    from procodewave.llm_review import review_commit
    diff = get_range_diff_text(Path(root), base, head)
    return review_commit(diff, md, meta, provider=provider, model=model, api_key=key,
                         base_url=base_url)


def _author_login(repo: str, sha: str, payload: Dict[str, Any], api) -> str:
    """GitHub login of the commit author: the event, else the API; empty when neither knows"""
    head_commit = payload.get("head_commit") or {}
    login = (head_commit.get("author") or {}).get("username") or (payload.get("pusher") or {}).get("name") or ""
    if login or api is None:
        return login
    try:
        return ((api("GET", f"/repos/{repo}/commits/{sha}") or {}).get("author") or {}).get("login", "")
    except (RuntimeError, OSError, ValueError):  # the login only addresses the author: the review goes on
        return ""


def _commit_meta(root: str, repo: str, sha: str, payload: Dict[str, Any], api) -> Dict[str, Any]:
    fmt = _git(root, "log", "-1", "--format=%an%x00%ae%x00%s", sha).split("\0")
    fmt += [""] * (3 - len(fmt))
    login = _author_login(repo, sha, payload, api)
    clone = (payload.get("repository") or {}).get("clone_url") or f"https://github.com/{repo}.git"
    files = [x for x in _git(root, "diff", "--name-only", f"{sha}^1", sha).splitlines() if x]
    return {"repo": repo, "branch": os.environ.get("GITHUB_REF_NAME", ""), "sha": sha,
            "subject": fmt[2], "author": fmt[0], "email": fmt[1], "login": login,
            "clone_url": clone, "changed_files": files}


def _core_available() -> bool:
    try:
        import procodewave.core.pipeline  # noqa: F401
        return True
    except ImportError:
        return False


def _link_base(meta: Dict[str, Any], head: str) -> str:
    """Prefix of code line links (empty without repository info)"""
    repo = meta.get("repo", "")
    return f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/blob/{head}" if repo else ""


def _core_run(a, root: str, base: str, head: str, meta: Dict[str, Any]):
    from pathlib import Path
    from procodewave.core.pipeline import run_review as core_review
    # copilot signs in with the workflow token, so it takes no API key
    if getattr(a, "llm_engine", API_ENGINE) == COPILOT_ENGINE:
        opts = {"engine": COPILOT_ENGINE}
    else:
        key = _llm_key(a.llm_provider)
        opts = {"provider": a.llm_provider, "model": a.llm_model, "api_key": key,
                "base_url": a.llm_base_url} if llm_api.is_reachable(key, a.llm_base_url) else None
    return core_review(Path(root), base, head, profile_path=a.profile or None, is_config_trusted=a.trust_repo_config == "true",
                       should_use_llm=bool(opts), llm_opts=opts, meta=meta, link_base=_link_base(meta, head))


def _core_review_dict(res) -> Dict[str, Any]:
    if res.llm and res.llm.get("llm_used"):
        return {"markdown": res.report_md, "defect_count": res.llm.get("defect_count", 0),
                "security_count": res.llm.get("security_count", 0), "llm_used": True}
    sec = sum(1 for f in res.findings if f.category == "security")
    return {"markdown": res.report_md, "defect_count": len(res.findings) - sec,
            "security_count": sec, "llm_used": False}


def _publish_extras(a, api, repo: str, res, head: str, pr_number: Optional[int], root: str,
                    base: str) -> None:
    """SARIF upload / inline review / Check Run. Missing permission only leaves a note."""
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
            from procodewave.diff_reader import get_range_diff_text
            diff = get_range_diff_text(Path(root), base, head)
            r = sinks.post_pr_review(api, repo, pr_number, head, res.findings, diff,
                                     t("ProCodeWave inline review (findings: {count})", count=len(res.findings)))
            print(t("[procodewave] inline: {inline}, duplicates: {duplicates}, moved to the summary: {overflow}",
                    inline=r["inline"], duplicates=r["duplicates"], overflow=len(r["overflow"])))
        if pr_number:
            c = sinks.sync_check_run(api, repo, head, res.findings, a.fail_on)
            if c:
                print(f"[procodewave] check run: {c}")
    except RuntimeError as e:
        print(t("[procodewave] Extra output failed (ignored): {error}", error=e), file=sys.stderr)


def run_check(repo_root: str, base: str, head: str) -> Dict[str, Any]:
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("launch.py")), "check", "--repo-path", repo_root,
                        "--base", base, "--head", head, "--json"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=environment_for_tools(Path(repo_root), {"PROCODEWAVE_LANG": get_language()}))
    if r.returncode not in (0, 1):
        raise RuntimeError(t("pro-codewave check failed (rc={code}): {detail}", code=r.returncode, detail=r.stderr[-1000:]))
    out = r.stdout
    try:
        return json.loads(out)
    except ValueError:
        i = out.find("{")
        if i < 0:
            raise RuntimeError(t("Could not parse the procodewave JSON: {detail}", detail=r.stderr[-500:]))
        return json.loads(out[i:])
