#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Joern CPG build and full call-graph JSON exporter for local repositories."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from procodewave.core.trust import is_from_repository
from procodewave.i18n import t
from procodewave.repository import get_procodewave_home
from procodewave.repository_files import SKIP_DIRS

_KIT_ROOT = Path(__file__).resolve().parent.parent


def resolve_joern_script() -> Path:
    candidates = [
        _KIT_ROOT / "joern" / "export_joern_callgraph.sc",
        get_procodewave_home() / "joern" / "export_joern_callgraph.sc",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def resolve_joern_bin() -> Optional[Path]:
    env_bin = (os.environ.get("PROCODEWAVE_JOERN_BIN") or "").strip()
    if env_bin and Path(env_bin).exists():
        return Path(env_bin).resolve()

    home = get_procodewave_home()
    ext = "joern.bat" if os.name == "nt" else "joern"
    for cand in [
        home / "tools" / "joern-cli" / ext,
        _KIT_ROOT.parent / "tools" / "joern-cli" / ext,
        _KIT_ROOT / "tools" / "joern-cli" / ext,
    ]:
        if cand.exists():
            return cand.resolve()

    found = shutil.which(ext) or shutil.which("joern")
    return Path(found).resolve() if found else None


def resolve_java_home() -> Optional[Path]:
    env_java = (os.environ.get("PROCODEWAVE_JAVA_HOME") or "").strip()
    if env_java and Path(env_java).exists():
        return Path(env_java).resolve()

    for base in [
        get_procodewave_home() / "tools",
        _KIT_ROOT.parent / "tools",
        _KIT_ROOT / "tools",
    ]:
        if base.exists():
            jdks = sorted(base.glob("jdk-*"), reverse=True)
            for j in jdks:
                if j.is_dir() and ((j / "bin" / "java.exe").exists() or (j / "bin" / "java").exists()):
                    return j.resolve()

    sys_jh = (os.environ.get("JAVA_HOME") or "").strip()
    if sys_jh and Path(sys_jh).exists():
        return Path(sys_jh).resolve()
    return None


def _make_link(link_path: Path, target_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            capture_output=True,
            text=True,
            check=True,
        )
    else:
        os.symlink(target_path, link_path)


def _remove_stage_dir(stage_dir: Path) -> None:
    if not stage_dir.exists():
        return
    if os.name == "nt":
        for child in stage_dir.iterdir():
            if child.is_dir():
                subprocess.run(["cmd", "/c", "rmdir", str(child)], capture_output=True)
    shutil.rmtree(stage_dir, ignore_errors=True)


def stage_source_roots(repo_root: Path, stage_dir: Path) -> Tuple[Path, str, int]:
    """
    Create lightweight junctions/symlinks to Java (or C/C++) source roots
    to avoid feeding node_modules/frontend/test assets into Joern.
    Returns (input_dir, lang, linked_count).
    """
    _remove_stage_dir(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    linked = 0
    settings_gradle = repo_root / "settings.gradle"
    if settings_gradle.exists():
        text = settings_gradle.read_text(encoding="utf-8", errors="ignore")
        modules = re.findall(r"include\s+['\"]([^'\"]+)['\"]", text)
        for mod in modules:
            mod_rel = mod.lstrip(":").replace(":", "/")
            java_src = repo_root / mod_rel / "src" / "main" / "java"
            if java_src.is_dir():
                safe_name = mod_rel.replace("/", "_")
                _make_link(stage_dir / safe_name, java_src)
                linked += 1

    if linked == 0:
        for root, dirs, _ in os.walk(repo_root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            p = Path(root)
            if p.name == "java" and p.parent.name == "main" and p.parent.parent.name == "src":
                rel = str(p.relative_to(repo_root)).replace("\\", "_").replace("/", "_")
                _make_link(stage_dir / rel, p)
                linked += 1

    if linked > 0:
        return stage_dir, "java", linked

    # Check if repository has C/C++ sources instead of Java
    has_cpp = False
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        if any(f.endswith((".c", ".cpp", ".cc", ".h", ".hpp")) for f in files):
            has_cpp = True
            break
    if has_cpp:
        return repo_root, "c", 1

    return repo_root, "none", 0


def _not_built(out_file: Path, reason: str, is_skipped: bool = True) -> Dict[str, object]:
    return {"ok": False, "skipped": is_skipped, "reason": reason, "out_file": str(out_file)}


def _joern_environment(cache_dir: Path, input_dir: Path, out_file: Path, lang: str, java_opts: str) -> Dict[str, str]:
    env = os.environ.copy()
    java_home = resolve_java_home()
    if java_home:
        env["JAVA_HOME"] = str(java_home)
        env["PATH"] = f"{java_home / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    env["JAVA_OPTS"] = java_opts
    env["JOERN_INPUT"] = str(input_dir).replace("\\", "/")
    env["JOERN_OUT"] = str(out_file).replace("\\", "/")
    env["JOERN_PROJECT"] = f"cb_{cache_dir.name}"
    env["JOERN_LANG"] = lang
    return env


def _run_joern(joern_bin: Path, script_file: Path, cache_dir: Path, env: Dict[str, str]) -> subprocess.CompletedProcess:
    joern_workdir = cache_dir / "joern_workspace"
    joern_workdir.mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        [str(joern_bin), "--script", str(script_file)],
        cwd=str(joern_workdir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )


def _summarize_callgraph(out_file: Path) -> Dict[str, object]:
    try:
        data = json.loads(out_file.read_text(encoding="utf-8"))
        return {
            "ok": True,
            "skipped": False,
            "method_count": data.get("method_count", 0),
            "exported_methods": len(data.get("callers", {})),
            "out_file": str(out_file),
        }
    except Exception as exc:
        return _not_built(out_file, t("Could not parse the Joern result: {error}", error=exc), is_skipped=False)


def build_joern_callgraph(
    repo_root: Path,
    cache_dir: Path,
    java_opts: str = "-Xmx4g",
) -> Dict[str, object]:
    out_file = cache_dir / "joern_callgraph.json"
    joern_bin = resolve_joern_bin()
    # Windows may find joern.bat of the current (scanned) directory first
    if not joern_bin or is_from_repository(str(joern_bin), repo_root):
        return _not_built(out_file, t("Joern CLI not found. (optional; if installed, set PROCODEWAVE_JOERN_BIN)"))

    script_file = resolve_joern_script()
    if not script_file.exists():
        return _not_built(out_file, t("Joern script not found: {path}", path=script_file))

    stage_dir = cache_dir / "joern_stage"
    input_dir, lang, linked = stage_source_roots(repo_root, stage_dir)
    if lang == "none" or linked == 0:
        _remove_stage_dir(stage_dir)
        return _not_built(out_file, t("No Java or C/C++ source root; skipping Joern indexing."))

    try:
        res = _run_joern(joern_bin, script_file, cache_dir, _joern_environment(cache_dir, input_dir, out_file, lang, java_opts))
    finally:
        _remove_stage_dir(stage_dir)

    if res.returncode != 0 or not out_file.exists():
        err_tail = (res.stderr or res.stdout or "").strip()[-800:]
        return _not_built(out_file, t("Joern failed (exit={code}): {detail}", code=res.returncode, detail=err_tail), is_skipped=False)
    return _summarize_callgraph(out_file)


def load_joern_callers(cache_dir: Path) -> Dict[str, List[str]]:
    cg_file = cache_dir / "joern_callgraph.json"
    if not cg_file.exists():
        return {}
    try:
        data = json.loads(cg_file.read_text(encoding="utf-8"))
        callers = data.get("callers") or {}
        return callers if isinstance(callers, dict) else {}
    except Exception:
        return {}
