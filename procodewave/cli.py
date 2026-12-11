#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified local CLI for developer pre-commit ProCodeWave analysis."""

import argparse
import json
import shutil
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Optional

from procodewave.core.profile import ProfileError
from procodewave.core.settings import load_effective_settings, user_config_path
from procodewave.endpoint_indexer import build_endpoint_mapping
from procodewave.git_ops import (
    get_diff_text,
    get_head_hash,
    get_range_diff_text,
    get_repo_cache_dir,
    resolve_repo_root,
    run_git,
)
from procodewave.joern_indexer import build_joern_callgraph, resolve_java_home, resolve_joern_bin
from procodewave.sql_indexer import build_sql_mapping
from procodewave.analyzers.java_web.analyze import analyze_changes
from procodewave.analyzers.java_web.report import count_findings, format_markdown_report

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
            print(f"- Cache    : {cache_dir} (meta={'exists' if (cache_dir / 'meta.json').exists() else 'none'})")
        except Exception as exc:
            print(f"- Repo     : {exc}")
    return 0


def _run_review(*args, **kwargs):
    from procodewave.core.pipeline import run_review
    return run_review(*args, **kwargs)


def cmd_review(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_path)
    llm_opts = {k: v for k, v in (
        ("engine", args.llm_engine), ("provider", args.llm_provider), ("model", args.llm_model), ("base_url", args.llm_base_url),
    ) if v}
    result = _run_review(
        repo_root, args.base, args.head or "HEAD",
        staged=args.staged, working=args.working, profile_path=args.profile,
        use_llm=args.llm, llm_opts=llm_opts or None, meta=None,
    )
    if args.format == "json":
        text = json.dumps({
            "profile": result.profile_name,
            "changed_files": result.changed_files,
            "notes": result.notes,
            "findings": [asdict(f) for f in result.findings],
        }, ensure_ascii=False, indent=2)
    elif args.format == "sarif":
        text = json.dumps(result.to_sarif(), ensure_ascii=False, indent=2)
    else:
        text = result.report_md
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"[procodewave] 결과 저장: {out.resolve()} (프로파일 {result.profile_name}, 지적 {len(result.findings)}건)")
    else:
        print(text)
        print(f"[procodewave] 프로파일 {result.profile_name}, 지적 {len(result.findings)}건", file=sys.stderr)
    for note in result.notes:
        print(f"[procodewave] note: {note}", file=sys.stderr)
    if args.fail_on == "none":
        return 0
    min_sev = "info" if args.fail_on == "findings" else args.fail_on
    return 1 if result.count(min_sev) > 0 else 0


_EXT_LANG = {
    ".java": "java-web", ".jsp": "java-web", ".jspf": "java-web",
    ".py": "python",
    ".js": "node", ".jsx": "node", ".ts": "node", ".tsx": "node", ".mjs": "node",
    ".go": "go",
}
_PRESETS = {
    "java-web": ["java-web", "semgrep", "generic"],
    "python": ["ruff", "bandit", "semgrep", "generic"],
    "node": ["eslint", "semgrep", "generic"],
    "go": ["gosec", "semgrep", "generic"],
    "generic": ["generic"],
}


def _detect_profile(repo_root: Path):
    res = run_git(repo_root, ["ls-files"])
    files = [ln for ln in res.stdout.splitlines() if ln.strip()] if res.returncode == 0 else []
    if not files:
        files = [str(p.relative_to(repo_root)) for p in repo_root.rglob("*")
                 if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts][:20000]
    counts = {}
    for f in files:
        lang = _EXT_LANG.get(Path(f).suffix.lower())
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    name = max(counts, key=counts.get) if counts else "generic"
    return name, _PRESETS[name], counts


def _init_from_example(repo_root: Path, is_overwrite: bool) -> int:
    example = Path(__file__).resolve().parent.parent / "config.example.yml"
    target = repo_root / ".pro-codewave.yml"
    if not example.is_file():
        raise RuntimeError(f"예시 파일이 없습니다: {example}")
    if target.exists() and not is_overwrite:
        raise RuntimeError(f"{target} 이미 존재합니다. 덮어쓰려면 --force")
    target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"[procodewave] 생성: {target} (config.example.yml 복사, 항목을 확인해 수정)")
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_path)
    if args.profile_cmd == "init" and args.from_example:
        return _init_from_example(repo_root, args.force)
    if args.profile_cmd == "detect":
        name, analyzers, counts = _detect_profile(repo_root)
        print(f"profile: {name}")
        print("analyzers: " + ", ".join(analyzers))
        print("files by language: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "(none)"))
        return 0
    detected, _a, _c = _detect_profile(repo_root)
    name = args.profile or detected
    analyzers = _PRESETS.get(name, ["generic"])
    target = repo_root / ".pro-codewave.yml"
    if target.exists() and not args.force:
        print(f"[procodewave] {target} 이미 존재합니다. 덮어쓰려면 --force", file=sys.stderr)
        return 1
    lines = [
        "version: 1",
        f"profile: {name}",
        "# base: origin/main      # 로컬 review 기본 비교 대상 (없으면 자동 감지)",
        "analyzers:",
    ]
    for a in analyzers:
        lines.append(f"  - {a}")
    lines += [
        'exclude: ["**/vendor/**", "**/node_modules/**", "**/*.min.js"]',
        "llm:",
        "  provider: none         # anthropic | openai | none",
        '  model: ""',
        "  max_diff_chars: 120000",
        "sinks:",
        "  pull_request: [pr-comment, sarif]",
        "  push_default_branch: [issue]",
        "  local: [markdown]",
        "fail_on: none            # none | low | medium | high | critical | findings",
        "",
    ]
    target.write_text("\n".join(lines), encoding="utf-8")
    print(f"[procodewave] 생성: {target} (profile={name}, analyzers={', '.join(analyzers)})")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_path)
    data, sources, notes = load_effective_settings(repo_root)
    # 비밀값은 출력하지 않음
    if isinstance(data.get("llm"), dict) and data["llm"].get("api_key"):
        data["llm"]["api_key"] = "***"
    print(json.dumps({"user_config": str(user_config_path()), "sources": sources, "notes": notes, "settings": data},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    from procodewave import hooks_install
    repo_root = resolve_repo_root(args.repo_path)
    if args.hook_cmd == "install":
        path, note = hooks_install.install_hook(repo_root, args.fail_on)
    else:
        path, note = hooks_install.uninstall_hook(repo_root)
    print(f"[procodewave] {path}: {note}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pro-codewave", description="Developer Local Pre-Commit ProCodeWave CLI")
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

    p_rev = sub.add_parser("review", help="Review a branch range / staged changes before opening a PR")
    p_rev.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_rev.add_argument("--base", help="Base ref (default: merge-base with default branch)")
    p_rev.add_argument("--head", default="HEAD", help="Head ref (default HEAD)")
    p_rev.add_argument("--staged", action="store_true", help="Review only staged changes")
    p_rev.add_argument("--working", action="store_true", help="Review working tree changes")
    p_rev.add_argument("--profile", help="Path to .pro-codewave.yml / .pro-codewave.json")
    p_rev.add_argument("--llm", action="store_true", help="Add LLM review")
    p_rev.add_argument("--llm-provider", help="anthropic | openai")
    p_rev.add_argument("--llm-model")
    p_rev.add_argument("--llm-engine", choices=["api", "claude-cli", "codex-cli"],
                       help="api (default) or a logged-in agent CLI, read-only")
    p_rev.add_argument("--llm-base-url")
    p_rev.add_argument("--format", choices=["md", "json", "sarif"], default="md")
    p_rev.add_argument("--output", help="Write result to FILE (utf-8)")
    p_rev.add_argument("--fail-on", choices=["none", "low", "medium", "high", "critical", "findings"],
                       default="none", help="Exit 1 when findings at/above this severity exist")
    p_rev.set_defaults(func=cmd_review)

    p_prof = sub.add_parser("profile", help="Detect or scaffold the .pro-codewave.yml profile")
    prof_sub = p_prof.add_subparsers(dest="profile_cmd", required=True)
    p_pd = prof_sub.add_parser("detect", help="Print detected profile and analyzers")
    p_pd.add_argument("--repo-path")
    p_pd.set_defaults(func=cmd_profile)
    p_pi = prof_sub.add_parser("init", help="Write a starter .pro-codewave.yml")
    p_pi.add_argument("--repo-path")
    p_pi.add_argument("--profile", help="java-web | python | node | go | generic (default: detected)")
    p_pi.add_argument("--from-example", action="store_true", help="Copy config.example.yml with all comments")
    p_pi.add_argument("--force", action="store_true", help="Overwrite existing file")
    p_pi.set_defaults(func=cmd_profile)

    p_cfg = sub.add_parser("config", help="Show the effective settings (user + project)")
    cfg_sub = p_cfg.add_subparsers(dest="config_cmd", required=True)
    p_cs = cfg_sub.add_parser("show")
    p_cs.add_argument("--repo-path")
    p_cs.set_defaults(func=cmd_config)

    p_hook = sub.add_parser("hook", help="Install/uninstall pre-push hook running `pro-codewave review`")
    hook_sub = p_hook.add_subparsers(dest="hook_cmd", required=True)
    for hn in ("install", "uninstall"):
        hp = hook_sub.add_parser(hn)
        hp.add_argument("--repo-path")
        if hn == "install":
            hp.add_argument("--fail-on", choices=["none", "low", "medium", "high", "critical", "findings"],
                            default="none")
        hp.set_defaults(func=cmd_hook)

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
    try:
        return int(args.func(args) or 0)
    except (RuntimeError, ProfileError) as error:
        # 사용자 입력 오류: traceback 없이 종료 코드 2
        print(f"[procodewave] {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
