"""init, check, cache-dir, doctor 명령"""
import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional
from procodewave.endpoint_indexer import build_endpoint_mapping
from procodewave.git_ops import get_diff_text, get_head_hash, get_range_diff_text, get_repo_cache_dir, resolve_repo_root, run_git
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
        return "로컬 인덱스가 아직 생성되지 않았습니다. `pro-codewave init` 실행 시 SQL/Endpoint/Joern 정밀 추적이 활성화됩니다."
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        idx_head = meta.get("head_commit") or ""
        cur_head = get_head_hash(repo_root)
        if idx_head and cur_head and idx_head != cur_head:
            cnt = run_git(repo_root, ["rev-list", "--count", f"{idx_head}..{cur_head}"])
            behind = cnt.stdout.strip() if cnt.returncode == 0 else "?"
            return f"로컬 인덱스가 현재 HEAD보다 {behind}커밋 이전({idx_head[:8]}) 기준입니다. 필요시 `pro-codewave update-index`로 갱신하세요."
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
            print(f"[ProCodeWave] `{repo_root.name}` ({mode})에 검사할 변경 사항이 없습니다.")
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
            print(f"- Cache    : {cache_dir}")
            meta_file = cache_dir / "meta.json"
            if meta_file.exists():
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                print(f"- Index    : {meta.get('indexed_at')} · SQL {meta.get('sql_count')}건 · "
                      f"엔드포인트 {meta.get('endpoint_count')}건 · Joern {'사용' if (meta.get('joern') or {}).get('ok') else '없음'}")
            else:
                print("- Index    : init 기록 없음 (review 는 Java 색인을 자동 생성, Joern 호출 그래프만 init 필요)")
        except Exception as exc:
            print(f"- Repo     : {exc}")
    return 0
