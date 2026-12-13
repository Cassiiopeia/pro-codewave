"""profile, config, hook 명령"""
import argparse
import json
import sys
from pathlib import Path
from procodewave import config_store
from procodewave.core.settings import load_effective_settings, load_user_config, user_config_path
from procodewave.core.languages import DEFAULT_ANALYZERS, EXTENSION_PROFILES
from procodewave.git_ops import resolve_repo_root, run_git


def _scaffold_analyzers(name: str) -> list:
    """설정 초안: 언어별 분석기 + semgrep + generic"""
    external = [a for a in DEFAULT_ANALYZERS.get(name, []) if a != 'generic']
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
    analyzers = _scaffold_analyzers(name)
    target = repo_root / ".pro-codewave.yml"
    config_store.require_regular_file(target)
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


def _cmd_config_key(args: argparse.Namespace) -> int:
    key = config_store.spec(args.key)
    # --global 쓰기는 git 저장소 밖에서도 가능
    repo_root = None if args.is_global else resolve_repo_root(args.repo_path)
    path = config_store.target_path(repo_root, args.is_global)
    value = key.parse(args.value) if args.config_cmd == "set" else None
    if args.config_cmd == "set":
        config_store.require_user_scope(args.key, value, args.is_global)
    if not args.is_global:
        config_store.require_regular_file(path)
    is_changed = config_store.write_value(path, args.key, value)
    if args.config_cmd == "unset":
        print(f"[procodewave] {path}: {args.key} {'삭제' if is_changed else '설정돼 있지 않음'}")
        return 0
    print(f"[procodewave] {path}: {args.key} = {json.dumps(value, ensure_ascii=False)}")
    if args.is_global:
        print("[procodewave] 저장소의 .pro-codewave 설정에 같은 키가 있으면 그 값이 우선합니다")
    return 0


def _cmd_config_get(args: argparse.Namespace) -> int:
    key = config_store.spec(args.key)
    if args.is_global:
        settings, _source = load_user_config()
    else:
        settings, _sources, _notes = load_effective_settings(resolve_repo_root(args.repo_path))
    value = config_store.lookup(settings, args.key)
    is_default = value is None
    shown = key.default if is_default else value
    text = shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False)
    print(text)
    if is_default:
        print("[procodewave] 설정하지 않아 기본값", file=sys.stderr)
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    if args.config_cmd in ("set", "unset"):
        return _cmd_config_key(args)
    if args.config_cmd == "get":
        return _cmd_config_get(args)
    if args.config_cmd == "keys":
        for name, key in config_store.KEYS.items():
            print(f"{name:20} {key.help} (기본: {json.dumps(key.default, ensure_ascii=False)})")
        return 0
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
        path, note = hooks_install.install_hook(repo_root, args.fail_on, args.trust_repo_config)
    else:
        path, note = hooks_install.uninstall_hook(repo_root)
    print(f"[procodewave] {path}: {note}")
    return 0
