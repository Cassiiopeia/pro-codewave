#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified local CLI for developer pre-commit DiffGuard analysis."""

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from diffguard.endpoint_indexer import build_endpoint_mapping
from diffguard.git_ops import (
    get_diff_text,
    get_head_hash,
    get_range_diff_text,
    get_repo_cache_dir,
    resolve_repo_root,
    run_git,
)
from diffguard.joern_indexer import build_joern_callgraph, resolve_java_home, resolve_joern_bin
from diffguard.sql_indexer import build_sql_mapping
from diffguard.static_analyzer import analyze_changes, count_findings, format_markdown_report

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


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
        return "로컬 인덱스가 아직 생성되지 않았습니다. `diffguard init` 실행 시 SQL/Endpoint/Joern 정밀 추적이 활성화됩니다."
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        idx_head = meta.get("head_commit") or ""
        cur_head = get_head_hash(repo_root)
        if idx_head and cur_head and idx_head != cur_head:
            cnt = run_git(repo_root, ["rev-list", "--count", f"{idx_head}..{cur_head}"])
            behind = cnt.stdout.strip() if cnt.returncode == 0 else "?"
            return f"로컬 인덱스가 현재 HEAD보다 {behind}커밋 이전({idx_head[:8]}) 기준입니다. 필요시 `diffguard update-index`로 갱신하세요."
    except Exception:
        pass
    return ""


def cmd_init(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_path)
    cache_dir = get_repo_cache_dir(repo_root, args.index_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    print(f"[*] 저장소 인덱싱 시작: {repo_root}")
    print(f"[*] 캐시 경로: {cache_dir}")

    sql_map = build_sql_mapping(repo_root, cache_dir / "sql_mapping.json")
    print(f"[+] SQL 매핑 완료: {len(sql_map)}건")

    ep_map = build_endpoint_mapping(repo_root, cache_dir / "endpoint_mapping.json")
    print(f"[+] 엔드포인트 매핑 완료: {len(ep_map)}건")

    if args.skip_joern or args.sql_ep_only:
        joern_res = {"ok": False, "skipped": True, "reason": "사용자 옵션(--skip-joern / --sql-ep-only)으로 생략"}
        print("[*] Joern CPG 인덱싱 생략됨")
    else:
        print(f"[*] Joern CPG 호출 그래프 추출 중 (JAVA_OPTS={args.java_opts}, 수 분 소요될 수 있음)...")
        joern_res = build_joern_callgraph(repo_root, cache_dir, java_opts=args.java_opts)
        if joern_res.get("ok"):
            print(f"[+] Joern 호출 그래프 완료: {joern_res.get('exported_methods', 0)}개 메서드")
        else:
            print(f"[!] Joern 인덱싱 경고: {joern_res.get('reason')} (실시간 git grep 폴백으로 동작 가능)")

    _write_meta(cache_dir, repo_root, joern_res, len(sql_map), len(ep_map))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_path)
    cache_dir = get_repo_cache_dir(repo_root, args.index_dir)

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
            include_untracked=not args.no_untracked,
        )
    if not diff_text.strip():
        if args.json:
            print(json.dumps({"target": mode, "repo": repo_root.name, "changed_files": [], "message": "변경된 내역이 없습니다."}, ensure_ascii=False))
        else:
            print(f"[DiffGuard] `{repo_root.name}` ({mode})에 검사할 변경 사항이 없습니다.")
        return 0

    label = f"{args.base}...{commit_hash}" if mode == "range" else commit_hash or f"{mode} (로컬 커밋 전 변경분)"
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
    repo_root = resolve_repo_root(args.repo_path)
    cache_dir = get_repo_cache_dir(repo_root, args.index_dir)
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
            repo_root = resolve_repo_root(args.repo_path)
            cache_dir = get_repo_cache_dir(repo_root, args.index_dir)
            print(f"- Repo     : {repo_root}")
            print(f"- Cache    : {cache_dir} (meta={'exists' if (cache_dir / 'meta.json').exists() else 'none'})")
        except Exception as exc:
            print(f"- Repo     : {exc}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="diffguard", description="Developer Local Pre-Commit DiffGuard CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Build SQL/Endpoint/Joern indexes for a repository")
    p_init.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_init.add_argument("--index-dir", help="Custom cache directory")
    p_init.add_argument("--skip-joern", action="store_true", help="Skip Joern CPG generation")
    p_init.add_argument("--sql-ep-only", action="store_true", help="Rebuild only SQL & Endpoint mappings")
    p_init.add_argument("--java-opts", default="-Xmx4g", help="JVM heap options for Joern (default: -Xmx4g)")
    p_init.set_defaults(func=cmd_init)

    p_upd = sub.add_parser("update-index", help="Refresh indexes after git pull/merge")
    p_upd.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_upd.add_argument("--index-dir", help="Custom cache directory")
    p_upd.add_argument("--skip-joern", action="store_true", help="Skip Joern rebuild")
    p_upd.add_argument("--sql-ep-only", action="store_true", help="Rebuild only SQL & Endpoint mappings (fast)")
    p_upd.add_argument("--java-opts", default="-Xmx4g", help="JVM heap options for Joern")
    p_upd.set_defaults(func=cmd_init)

    p_chk = sub.add_parser("check", help="Analyze pre-commit local changes or a commit")
    p_chk.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_chk.add_argument("--index-dir", help="Custom cache directory")
    p_chk.add_argument("--pre-commit", action="store_true", help="Inspect staged + unstaged + untracked changes (default)")
    p_chk.add_argument("--staged", action="store_true", help="Inspect only git staged changes")
    p_chk.add_argument("--working", action="store_true", help="Inspect only unstaged working tree changes")
    p_chk.add_argument("--commit", help="Inspect a specific commit hash")
    p_chk.add_argument("--no-untracked", action="store_true", help="Ignore untracked files")
    p_chk.add_argument("--json", action="store_true", help="Print JSON output instead of Markdown")
    p_chk.add_argument("--base", help="Base ref for range diff (base...head)")
    p_chk.add_argument("--head", help="Head ref for range diff (default HEAD)")
    p_chk.add_argument("--output", help="Write report to FILE (utf-8) instead of stdout")
    p_chk.add_argument("--fail-on", choices=["none", "findings"], default="none", help="Exit 1 when findings exist")
    p_chk.set_defaults(func=cmd_check)

    p_cdir = sub.add_parser("cache-dir", help="Print resolved shared cache directory path for a repository")
    p_cdir.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_cdir.add_argument("--index-dir", help="Custom cache directory")
    p_cdir.set_defaults(func=cmd_cache_dir)

    p_doc = sub.add_parser("doctor", help="Check local environment and index status")
    p_doc.add_argument("--repo-path", default=".", help="Optional git repository path")
    p_doc.add_argument("--index-dir", help="Custom cache directory")
    p_doc.set_defaults(func=cmd_doctor)

    return parser


def _normalize_argv(argv):
    raw = list(sys.argv[1:] if argv is None else argv)
    out = []
    i = 0
    while i < len(raw):
        tok = raw[i]
        if tok == "--java-opts" and i + 1 < len(raw) and raw[i + 1].startswith("-"):
            out.append(f"--java-opts={raw[i + 1]}")
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(argv))
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
