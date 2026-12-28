"""init, check, cache-dir and doctor commands"""
import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional
from procodewave.i18n import t
from procodewave.endpoint_indexer import build_endpoint_mapping
from procodewave.diff_reader import get_diff_text, get_range_diff_text
from procodewave.git_command import get_head_hash, run_git
from procodewave.repository import get_repository_cache_dir, resolve_repository_root
from procodewave.joern_indexer import build_joern_callgraph, resolve_java_home, resolve_joern_bin
from procodewave.sql_indexer import build_sql_mapping
from procodewave.analyzers.java_web.analyze import analyze_changes
from procodewave.analyzers.java_web.report import count_findings, format_markdown_report


def _write_meta(cache_dir: Path, repo_root: Path, joern_res: dict, sql_count: int, ep_count: int) -> dict:
    meta = {
        "repo_name": repo_root.name,
        "repo_root": str(repo_root),
        "head_commit": get_head_hash(repo_root),
        "indexed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sql_count": sql_count,
        "endpoint_count": ep_count,
        "joern": joern_res,
    }
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


def _check_index_staleness(repo_root: Path, cache_dir: Path) -> str:
    meta_file = cache_dir / "meta.json"
    if not meta_file.exists():
        return t("The local index has not been built yet. Run `pro-codewave init` to enable precise "
                 "SQL/Endpoint/Joern tracing.")
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        idx_head = meta.get("head_commit") or ""
        cur_head = get_head_hash(repo_root)
        if idx_head and cur_head and idx_head != cur_head:
            cnt = run_git(repo_root, ["rev-list", "--count", f"{idx_head}..{cur_head}"])
            behind = cnt.stdout.strip() if cnt.returncode == 0 else "?"
            return t("The local index is {behind} commit(s) behind HEAD (built at {head}). "
                     "Refresh it with `pro-codewave update-index` if needed.", behind=behind, head=idx_head[:8])
    except Exception:  # the freshness hint is optional: any failure just omits it
        pass
    return ""


def cmd_init(args: argparse.Namespace) -> int:
    repo_root = resolve_repository_root(args.repo_path)
    cache_dir = get_repository_cache_dir(repo_root, args.index_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    print(t("[*] Indexing repository: {path}", path=repo_root))
    print(t("[*] Cache directory: {path}", path=cache_dir))

    sql_map = build_sql_mapping(repo_root, cache_dir / "sql_mapping.json")
    print(t("[+] SQL mapping done: {count}", count=len(sql_map)))

    ep_map = build_endpoint_mapping(repo_root, cache_dir / "endpoint_mapping.json")
    print(t("[+] Endpoint mapping done: {count}", count=len(ep_map)))

    if args.skip_joern or args.sql_ep_only:
        joern_res = {"ok": False, "skipped": True, "reason": t("Skipped by option (--skip-joern / --sql-ep-only)")}
        print(t("[*] Joern CPG indexing skipped"))
    else:
        print(t("[*] Extracting the Joern CPG call graph (JAVA_OPTS={opts}, may take several minutes)...",
                opts=args.java_opts))
        joern_res = build_joern_callgraph(repo_root, cache_dir, java_opts=args.java_opts)
        if joern_res.get("ok"):
            print(t("[+] Joern call graph done: {count} methods", count=joern_res.get("exported_methods", 0)))
        else:
            print(t("[!] Joern indexing warning: {reason} (analysis can fall back to live git grep)",
                    reason=joern_res.get("reason")))

    _write_meta(cache_dir, repo_root, joern_res, len(sql_map), len(ep_map))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    repo_root = resolve_repository_root(args.repo_path)
    cache_dir = get_repository_cache_dir(repo_root, args.index_dir)

    mode = "pre-commit"
    commit_hash: Optional[str] = None
    if args.commit:
        mode = "commit"
        commit_hash = args.commit
    elif args.staged:
        mode = "staged"
    elif args.working:
        mode = "working"

    if args.base:
        mode = "range"
        commit_hash = args.head or "HEAD"
        diff_text = get_range_diff_text(repo_root, args.base, commit_hash)
    else:
        diff_text = get_diff_text(
            repo_root,
            mode=mode,
            commit_hash=commit_hash,
            should_include_untracked=not args.no_untracked,
        )
    if not diff_text.strip():
        if args.json:
            print(json.dumps({"target": mode, "repo": repo_root.name, "changed_files": [], "message": t("No changes.")}, ensure_ascii=False))
        else:
            print(t("[ProCodeWave] Nothing to check in `{repo}` ({mode}).", repo=repo_root.name, mode=mode))
        return 0

    label = f"{args.base}...{commit_hash}" if mode == "range" else commit_hash or t("{mode} (local changes before commit)", mode=mode)
    report = analyze_changes(repo_root, cache_dir, diff_text, target_label=label, commit_hash=commit_hash)
    findings = count_findings(report)
    if args.json:
        report["finding_count"] = findings
        out = json.dumps(report, indent=2, ensure_ascii=False)
    else:
        warn = _check_index_staleness(repo_root, cache_dir)
        out = format_markdown_report(report, index_warning=warn)
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
    else:
        print(out)
    return 1 if args.fail_on == "findings" and findings else 0


def cmd_cache_dir(args: argparse.Namespace) -> int:
    repo_root = resolve_repository_root(args.repo_path)
    cache_dir = get_repository_cache_dir(repo_root, args.index_dir)
    print(str(cache_dir))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    git_bin = shutil.which("git")
    joern_bin = resolve_joern_bin()
    java_home = resolve_java_home()
    print(f"- Python   : {sys.executable} ({sys.version.split()[0]})")
    print(f"- Git      : {git_bin or 'MISSING'}")
    print(f"- JDK 21   : {java_home or 'MISSING'}")
    print(f"- Joern    : {joern_bin or 'MISSING'}")
    try:
        import sqlparse  # noqa: F401
        import bs4  # noqa: F401
        print("- Py deps  : sqlparse, beautifulsoup4 OK")
    except ImportError as exc:
        print(f"- Py deps  : MISSING ({exc})")

    if args.repo_path:
        try:
            repo_root = resolve_repository_root(args.repo_path)
            cache_dir = get_repository_cache_dir(repo_root, args.index_dir)
            print(f"- Repo     : {repo_root}")
            print(f"- Cache    : {cache_dir}")
            meta_file = cache_dir / "meta.json"
            if meta_file.exists():
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                joern = t("in use") if (meta.get("joern") or {}).get("ok") else t("none")
                print("- Index    : " + t("{when} · SQL {sql} · endpoints {endpoints} · Joern {joern}",
                                          when=meta.get("indexed_at"), sql=meta.get("sql_count"),
                                          endpoints=meta.get("endpoint_count"), joern=joern))
            else:
                print("- Index    : " + t("no init record (review builds the Java index itself; "
                                          "only the Joern call graph needs init)"))
        except Exception as exc:
            print(f"- Repo     : {exc}")
    return 0
