"""profile, config and hook commands"""
import argparse
import json
import sys
from pathlib import Path
from procodewave import config_store, llm_copilot
from procodewave.i18n import t
from procodewave.core.settings import load_effective_settings, load_user_config, user_config_path
from procodewave.core.languages import DEFAULT_ANALYZERS, EXTENSION_PROFILES
from procodewave.git_command import run_git
from procodewave.repository import resolve_repository_root
from procodewave.core.profile import ProfileError

def _scaffold_analyzers(name: str) -> list:
    """Starter config: per-language analyzers + semgrep + generic"""
    if name not in DEFAULT_ANALYZERS:
        available = ", ".join(sorted(DEFAULT_ANALYZERS))
        raise ProfileError(
            t(
                "Unknown profile: {name} (available: {profiles})",
                name=name,
                profiles=available,
            )
        )

    external = [
        a for a in DEFAULT_ANALYZERS[name] if a != 'generic'
    ]
    return external + (['semgrep'] if external else []) + ['generic']


def _detect_profile(repo_root: Path):
    res = run_git(repo_root, ["ls-files"])
    files = [ln for ln in res.stdout.splitlines() if ln.strip()] if res.returncode == 0 else []
    if not files:
        files = [str(p.relative_to(repo_root)) for p in repo_root.rglob("*")
                 if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts][:20000]
    counts = {}
    for f in files:
        lang = EXTENSION_PROFILES.get(Path(f).suffix.lower())
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    name = max(counts, key=counts.get) if counts else "generic"
    return name, _scaffold_analyzers(name), counts


def _init_from_example(repo_root: Path, is_overwrite: bool) -> int:
    example = Path(__file__).resolve().parent.parent / "config.example.yml"
    target = repo_root / ".pro-codewave.yml"
    config_store.require_regular_file(target)
    if not example.is_file():
        raise RuntimeError(t("Example file not found: {path}", path=example))
    if target.exists() and not is_overwrite:
        raise RuntimeError(t("{path} already exists. Use --force to overwrite", path=target))
    target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    print(t("[procodewave] Created: {path} (copy of config.example.yml; review and edit the entries)", path=target))
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    repo_root = resolve_repository_root(args.repo_path)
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
    analyzers = _scaffold_analyzers(name)
    target = repo_root / ".pro-codewave.yml"
    config_store.require_regular_file(target)
    if target.exists() and not args.force:
        print("[procodewave] " + t("{path} already exists. Use --force to overwrite", path=target), file=sys.stderr)
        return 1
    lines = [
        "version: 1",
        f"profile: {name}",
        "# base: origin/main      # " + t("default base of a local review (auto-detected when absent)"),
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
        "fail_on: none            # none | low | medium | high | critical | findings",
        "",
    ]
    target.write_text("\n".join(lines), encoding="utf-8")
    print(t("[procodewave] Created: {path} (profile={profile}, analyzers={analyzers})",
            path=target, profile=name, analyzers=", ".join(analyzers)))
    return 0


def _cmd_config_key(args: argparse.Namespace) -> int:
    key = config_store.spec(args.key)
    # writing with --global also works outside a git repository
    repo_root = None if args.is_global else resolve_repository_root(args.repo_path)
    path = config_store.target_path(repo_root, args.is_global)
    value = key.parse(args.value) if args.config_cmd == "set" else None
    if args.config_cmd == "set":
        config_store.require_user_scope(args.key, value, args.is_global)
    if not args.is_global:
        config_store.require_regular_file(path)
    is_changed = config_store.write_value(path, args.key, value)
    if args.config_cmd == "unset":
        state = t("removed") if is_changed else t("is not set")
        print(f"[procodewave] {path}: {args.key} {state}")
        return 0
    print(f"[procodewave] {path}: {args.key} = {json.dumps(value, ensure_ascii=False)}")
    if args.key == "llm.engine" and value == llm_copilot.COPILOT_ENGINE:
        notice = llm_copilot.training_notice_once(user_config_path().parent)
        if notice:
            print(notice)
    if args.key == "llm.read_code" and value is True:
        print(t("[procodewave] claude-cli now sends the contents of the files it reads to the model, not only the "
                "changed lines. Turn off: `pro-codewave config set llm.read_code false --global`"))
        return 0
    if args.is_global:
        print(t("[procodewave] The same key in a repository's .pro-codewave config takes precedence"))
    return 0


def _cmd_config_get(args: argparse.Namespace) -> int:
    key = config_store.spec(args.key)
    if args.is_global:
        settings, _source = load_user_config()
    else:
        settings, _sources, _notes = load_effective_settings(resolve_repository_root(args.repo_path))
    value = config_store.lookup(settings, args.key)
    is_default = value is None
    shown = key.default if is_default else value
    if is_default and isinstance(shown, str):
        shown = t(shown)
    text = shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False)
    print(text)
    if is_default:
        print(t("[procodewave] Not set; showing the default"), file=sys.stderr)
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    if args.config_cmd in ("set", "unset"):
        return _cmd_config_key(args)
    if args.config_cmd == "get":
        return _cmd_config_get(args)
    if args.config_cmd == "keys":
        for name, key in config_store.KEYS.items():
            default = t(key.default) if isinstance(key.default, str) else key.default
            shown = t("default: {value}", value=json.dumps(default, ensure_ascii=False))
            print(f"{name:20} {t(key.help)} ({shown})")
        return 0
    repo_root = resolve_repository_root(args.repo_path)
    data, sources, notes = load_effective_settings(repo_root)
    # never print secrets
    if isinstance(data.get("llm"), dict) and data["llm"].get("api_key"):
        data["llm"]["api_key"] = "***"
    print(json.dumps({"user_config": str(user_config_path()), "sources": sources, "notes": notes, "settings": data},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    from procodewave import hooks_install
    repo_root = resolve_repository_root(args.repo_path)
    if args.hook_cmd == "install":
        path, note = hooks_install.install_hook(repo_root, args.fail_on, args.trust_repo_config)
    else:
        path, note = hooks_install.uninstall_hook(repo_root)
    print(f"[procodewave] {path}: {note}")
    return 0
