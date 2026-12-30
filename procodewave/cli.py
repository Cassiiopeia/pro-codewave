#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified local CLI for developer pre-commit ProCodeWave analysis."""
import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from procodewave import __version__, i18n, llm_copilot
from procodewave.i18n import t
from procodewave.core.profile import ProfileError
from procodewave.core.settings import resolve_language, user_config_path
from procodewave.repository import resolve_repository_root
from procodewave.cli_index import _write_meta, _check_index_staleness, cmd_init, cmd_check, cmd_cache_dir, cmd_doctor  # noqa: F401
from procodewave.cli_profile import _detect_profile, _init_from_example, cmd_profile, cmd_config, cmd_hook  # noqa: F401
from procodewave.core.languages import DEFAULT_ANALYZERS


def _run_review(*args, **kwargs):
    from procodewave.core.pipeline import run_review
    return run_review(*args, **kwargs)


def cmd_review(args: argparse.Namespace) -> int:
    repo_root = resolve_repository_root(args.repo_path)
    llm_opts = {k: v for k, v in (
        ("engine", args.llm_engine), ("provider", args.llm_provider), ("model", args.llm_model), ("base_url", args.llm_base_url),
    ) if v}
    if args.llm and args.llm_engine == llm_copilot.COPILOT_ENGINE:
        notice = llm_copilot.training_notice_once(user_config_path().parent)
        if notice:
            print(notice, file=sys.stderr)
    result = _run_review(
        repo_root, args.base, args.head or "HEAD",
        is_staged=args.staged, is_working_tree=args.working, profile_path=args.profile,
        should_use_llm=args.llm, llm_opts=llm_opts or None, meta=None,
        is_config_trusted=args.trust_repo_config,
    )
    ai_usage = None
    if args.ai_review:
        from procodewave.ai.review import run_ai_review
        from procodewave.core.pipeline import default_base
        found, ai_usage, ai_notes = run_ai_review(
            repo_root, args.base or default_base(repo_root, args.head or "HEAD"), args.head or "HEAD",
            args.ai_review, model=args.llm_model or "sonnet", report=result.report_md)
        result.findings += found
        result.notes += ai_notes
    if args.format == "json":
        text = json.dumps({
            **({"ai_usage": ai_usage} if ai_usage else {}),
            "profile": result.profile_name,
            "changed_files": result.changed_files,
            "notes": result.notes,
            "findings": [asdict(f) for f in result.findings],
        }, ensure_ascii=False, indent=2)
    elif args.format == "sarif":
        text = json.dumps(result.to_sarif(), ensure_ascii=False, indent=2)
    elif args.format == "text" or (args.format == "auto" and not args.output and sys.stdout.isatty() and not args.llm):
        # on a terminal show a colored screen instead of raw Markdown
        text = result.to_terminal(is_colored=sys.stdout.isatty() and "NO_COLOR" not in os.environ)
    else:
        text = result.report_md
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(t("[procodewave] Result saved: {path} (profile {profile}, findings: {count})",
                path=out.resolve(), profile=result.profile_name, count=len(result.findings)))
    else:
        print(text)
        print(t("[procodewave] profile {profile}, findings: {count}",
                profile=result.profile_name, count=len(result.findings)), file=sys.stderr)
    if args.format == "md" or args.output:
        for note in result.notes:
            print(f"[procodewave] note: {note}", file=sys.stderr)
    fail_on = args.fail_on or result.fail_on
    if fail_on == "none":
        return 0
    min_sev = "info" if fail_on == "findings" else fail_on
    return 1 if result.count(min_sev) > 0 else 0


def _add_index_commands(sub, lang: argparse.ArgumentParser) -> None:
    p_init = sub.add_parser("init", parents=[lang], help="Build SQL/Endpoint/Joern indexes for a repository")
    p_init.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_init.add_argument("--index-dir", help="Custom cache directory")
    p_init.add_argument("--skip-joern", action="store_true", help="Skip Joern CPG generation")
    p_init.add_argument("--sql-ep-only", action="store_true", help="Rebuild only SQL & Endpoint mappings")
    p_init.add_argument("--java-opts", default="-Xmx4g", help="JVM heap options for Joern (default: -Xmx4g)")
    p_init.set_defaults(func=cmd_init)

    p_upd = sub.add_parser("update-index", parents=[lang], help="Refresh indexes after git pull/merge")
    p_upd.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_upd.add_argument("--index-dir", help="Custom cache directory")
    p_upd.add_argument("--skip-joern", action="store_true", help="Skip Joern rebuild")
    p_upd.add_argument("--sql-ep-only", action="store_true", help="Rebuild only SQL & Endpoint mappings (fast)")
    p_upd.add_argument("--java-opts", default="-Xmx4g", help="JVM heap options for Joern")
    p_upd.set_defaults(func=cmd_init)


def _add_check_command(sub, lang: argparse.ArgumentParser) -> None:
    p_chk = sub.add_parser("check", parents=[lang], help="Analyze pre-commit local changes or a commit")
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


def _add_environment_commands(sub, lang: argparse.ArgumentParser) -> None:
    p_cdir = sub.add_parser("cache-dir", parents=[lang], help="Print resolved shared cache directory path for a repository")
    p_cdir.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_cdir.add_argument("--index-dir", help="Custom cache directory")
    p_cdir.set_defaults(func=cmd_cache_dir)

    p_doc = sub.add_parser("doctor", parents=[lang], help="Check local environment and index status")
    p_doc.add_argument("--repo-path", default=".", help="Optional git repository path")
    p_doc.add_argument("--index-dir", help="Custom cache directory")
    p_doc.set_defaults(func=cmd_doctor)


def _add_review_command(sub, lang: argparse.ArgumentParser) -> None:
    p_rev = sub.add_parser("review", parents=[lang], help="Review a branch range / staged changes before opening a PR")
    p_rev.add_argument("--repo-path", help="Target git repository path (defaults to cwd)")
    p_rev.add_argument("--base", help="Base ref (default: merge-base with default branch)")
    p_rev.add_argument("--head", default="HEAD", help="Head ref (default HEAD)")
    p_rev.add_argument("--staged", action="store_true", help="Review only staged changes")
    p_rev.add_argument("--working", action="store_true", help="Review working tree changes")
    p_rev.add_argument("--profile", help="Path to .pro-codewave.yml / .pro-codewave.json")
    p_rev.add_argument("--trust-repo-config", action="store_true",
                       help="Let the repository's config set commands and the LLM endpoint (only for repositories you trust)")
    p_rev.add_argument("--llm", action="store_true", help="Add LLM review")
    p_rev.add_argument("--llm-provider", help="anthropic | openai")
    p_rev.add_argument("--llm-model")
    p_rev.add_argument("--llm-engine", choices=["api", "claude-cli", "codex-cli", "copilot-cli"],
                       help="api (default) or a logged-in agent CLI, read-only")
    p_rev.add_argument("--llm-base-url")
    p_rev.add_argument("--ai-review", choices=["diff", "context", "deep", "harness"],
                       help="Experimental (#126): AI finds logic bugs with a second check; sends code to Claude")
    p_rev.add_argument("--format", choices=["auto", "text", "md", "json", "sarif"], default="auto",
                       help="auto: colored text on a terminal, Markdown otherwise")
    p_rev.add_argument("--output", help="Write result to FILE (utf-8)")
    p_rev.add_argument("--fail-on", choices=["none", "low", "medium", "high", "critical", "findings"],
                       help="Exit 1 when findings at/above this severity exist (default: `fail_on` setting, else none)")
    p_rev.set_defaults(func=cmd_review)


def _add_profile_commands(sub, lang: argparse.ArgumentParser) -> None:
    p_prof = sub.add_parser("profile", help="Detect or scaffold the .pro-codewave.yml profile")
    prof_sub = p_prof.add_subparsers(dest="profile_cmd", required=True)
    p_pd = prof_sub.add_parser("detect", parents=[lang], help="Print detected profile and analyzers")
    p_pd.add_argument("--repo-path")
    p_pd.set_defaults(func=cmd_profile)
    p_pi = prof_sub.add_parser("init", parents=[lang], help="Write a starter .pro-codewave.yml")
    p_pi.add_argument("--repo-path")
    p_pi.add_argument("--profile",choices=tuple(sorted(DEFAULT_ANALYZERS)),help="Built-in profile to initialize (default: detected)",)
    p_pi.add_argument("--from-example", action="store_true", help="Copy config.example.yml with all comments")
    p_pi.add_argument("--force", action="store_true", help="Overwrite existing file")
    p_pi.set_defaults(func=cmd_profile)


def _add_config_commands(sub, lang: argparse.ArgumentParser) -> None:
    p_cfg = sub.add_parser("config", help="Show the effective settings (user + project)")
    cfg_sub = p_cfg.add_subparsers(dest="config_cmd", required=True)
    p_cs = cfg_sub.add_parser("show", parents=[lang])
    p_cs.add_argument("--repo-path")
    p_cs.set_defaults(func=cmd_config)
    for cn, chelp in (("set", "Set a value"), ("get", "Print the effective value"), ("unset", "Remove a value")):
        cp = cfg_sub.add_parser(cn, parents=[lang], help=chelp)
        cp.add_argument("key", help="see `config keys`")
        if cn == "set":
            cp.add_argument("value", help="lists are comma separated")
        cp.add_argument("--repo-path")
        cp.add_argument("--global", dest="is_global", action="store_true",
                        help="user config (~/.pro-codewave/config.json) instead of the repository file")
        cp.set_defaults(func=cmd_config)
    cfg_sub.add_parser("keys", parents=[lang], help="List configurable keys").set_defaults(func=cmd_config)


def _add_hook_commands(sub, lang: argparse.ArgumentParser) -> None:
    p_hook = sub.add_parser("hook", help="Install/uninstall pre-push hook running `pro-codewave review`")
    hook_sub = p_hook.add_subparsers(dest="hook_cmd", required=True)
    for hn in ("install", "uninstall"):
        hp = hook_sub.add_parser(hn, parents=[lang])
        hp.add_argument("--repo-path")
        if hn == "install":
            hp.add_argument("--fail-on", choices=["none", "low", "medium", "high", "critical", "findings"],
                            default="none")
            hp.add_argument("--trust-repo-config", action="store_true",
                            help="pass --trust-repo-config to the review run by the hook")
        hp.set_defaults(func=cmd_hook)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pro-codewave", description="Developer Local Pre-Commit ProCodeWave CLI")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    # shared --lang option of every command
    lang = argparse.ArgumentParser(add_help=False)
    lang.add_argument("--lang", choices=i18n.available_languages(),
                      help="Output language (default: PROCODEWAVE_LANG, the `lang` setting, else en)")

    for add_commands in (_add_index_commands, _add_check_command, _add_environment_commands, _add_review_command,
                         _add_profile_commands, _add_config_commands, _add_hook_commands):
        add_commands(sub, lang)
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


def _language(args: argparse.Namespace) -> str:
    try:
        repo_root = resolve_repository_root(getattr(args, "repo_path", None))
    except (RuntimeError, OSError):
        repo_root = None
    # `profile init --profile` is a profile name, not a config file
    profile_path = args.profile if args.command == "review" else None
    return resolve_language(args.lang, repo_root, profile_path)


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(argv))
    with i18n.use(_language(args)):
        try:
            return int(args.func(args) or 0)
        except (RuntimeError, ProfileError) as error:
            # user input error: exit code 2 without a traceback
            print(f"[procodewave] {error}", file=sys.stderr)
            return 2


if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # replaced streams have no reconfigure: keep their encoding
        pass


if __name__ == "__main__":
    sys.exit(main())
