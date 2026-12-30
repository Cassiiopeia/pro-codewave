#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Spring Controller and Frontend JSP/JS endpoint mapping builder."""

import json
import os
import re
from pathlib import Path
from typing import Dict, List

from procodewave.core.lines import split_lines
from procodewave.core.file_cache import parse_with_cache
from procodewave.core.trust import is_outside_repository
from procodewave.repository_files import SKIP_DIRS, find_webapp_dirs, iter_repository_files

_CLASS_RM_RE = re.compile(
    r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?(?:\{([^}]+)\}|["\']([^"\']+)["\'])',
    re.DOTALL,
)
_METHOD_DECL_RE = re.compile(
    r'public\s+(?:[\w<>\[\],\s]+)\s+([a-zA-Z0-9_]+)\s*\([^\)]*\)\s*(?:throws\s+[\w\s,]+)?\s*\{'
)
_URL_PATTERN = re.compile(
    r'(?:url\s*:\s*|href\s*=\s*|action\s*=\s*|\$\.(?:post|get|ajax)\s*\(\s*|location\.href\s*=\s*)'
    r'["\']([^"\']+\.(?:do|action|json)[^"\']*)["\']',
    re.IGNORECASE,
)
_SIMPLE_URL_PATTERN = re.compile(
    r'["\']([^"\']+\.(?:do|action|json)(?:\?[^"\']*)?)["\']',
    re.IGNORECASE,
)


def normalize_url_path(raw_url: str) -> str:
    if not raw_url:
        return ""
    url = raw_url.strip().strip("\"'")
    url = re.split(r"[\?#]", url)[0]
    url = re.sub(r"<%.*?%>", "", url)
    url = re.sub(r"\$\{.*?\}", "", url)
    url = re.sub(r"^https?://[^/]+", "", url)
    url = re.sub(r"^\./+", "", url).lstrip("/")
    url = re.sub(r"\.\{ext:[^\}]+\}", "", url)
    base_path = re.sub(
        r"\.(?:do|action|json)$",
        "",
        url,
        flags=re.IGNORECASE,
    )
    return base_path.strip("/")


def _parse_controller(content: str, rel: str) -> Dict[str, List[dict]]:
    controllers: Dict[str, List[dict]] = {}
    if "@Controller" not in content and "@RestController" not in content:
        return controllers

    class_decl = re.search(r"public\s+class\s+([a-zA-Z0-9_]+)", content)
    if not class_decl:
        return controllers
    class_name = class_decl.group(1)
    class_prefix = ""
    c_rm = _CLASS_RM_RE.search(content[: class_decl.start()])
    if c_rm:
        class_prefix = normalize_url_path(c_rm.group(1) or c_rm.group(2) or "")

    lines = split_lines(content)
    for idx, line in enumerate(lines, 1):
        if not any(ann in line for ann in ("@RequestMapping", "@GetMapping", "@PostMapping", "@PutMapping", "@DeleteMapping")):
            continue
        url_candidates = []
        for lit in re.findall(r'["\']([^"\']+)["\']', line):
            if not lit.startswith("."):
                norm = normalize_url_path(lit)
                if norm:
                    url_candidates.append(norm)
        if not url_candidates:
            continue

        method_name = "unknown"
        method_line = idx
        for offset in range(1, 8):
            if idx - 1 + offset < len(lines):
                m_decl = _METHOD_DECL_RE.search(lines[idx - 1 + offset])
                if m_decl:
                    method_name = m_decl.group(1)
                    method_line = idx + offset
                    break

        for u in url_candidates:
            full_url = f"{class_prefix}/{u}".strip("/") if class_prefix else u
            controllers.setdefault(full_url, []).append(
                {
                    "class_name": class_name,
                    "controller_file": rel,
                    "method": method_name,
                    "method_line": method_line,
                    "annotation_line": idx,
                }
            )
    return controllers


def parse_controllers(repo_root: Path, cache_file: Path) -> Dict[str, List[dict]]:
    paths = [p for p in iter_repository_files(repo_root, (".java",)) if "controller" in p.name.lower()]
    controllers: Dict[str, List[dict]] = {}
    for _, found in parse_with_cache(cache_file, paths,
                                     lambda p, text: _parse_controller(text, p.relative_to(repo_root).as_posix())):
        for url, entries in found.items():
            controllers.setdefault(url, []).extend(entries)
    return controllers


def _parse_frontend_file(content: str, rel: str) -> Dict[str, List[dict]]:
    frontend_calls: Dict[str, List[dict]] = {}
    lines = split_lines(content)
    for idx, line in enumerate(lines, 1):
        matches = set()
        for m in _URL_PATTERN.finditer(line):
            matches.add(m.group(1))
        for m in _SIMPLE_URL_PATTERN.finditer(line):
            matches.add(m.group(1))
        for raw_u in matches:
            norm_u = normalize_url_path(raw_u)
            if not norm_u or len(norm_u) < 2:
                continue
            frontend_calls.setdefault(norm_u, []).append(
                {
                    "file": rel,
                    "line": idx,
                    "raw_url": raw_u,
                    "code_snippet": line.strip()[:100],
                }
            )
    return frontend_calls


def _frontend_paths(repo_root: Path, webapp_dirs: List[Path]):
    ignored = ("/sitelib/", "/storybook/", "/plugins/", "jquery", "bootstrap", ".min.")
    for web_dir in webapp_dirs:
        for root, dirs, files in os.walk(web_dir):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                path = Path(root) / name
                low = path.relative_to(repo_root).as_posix().lower()
                if name.endswith((".js", ".jsp")) and not any(word in low for word in ignored) \
                        and not is_outside_repository(path, repo_root):
                    yield path


def parse_frontend_calls(repo_root: Path, webapp_dirs: List[Path], cache_file: Path) -> Dict[str, List[dict]]:
    frontend_calls: Dict[str, List[dict]] = {}
    for _, found in parse_with_cache(cache_file, _frontend_paths(repo_root, webapp_dirs),
                                     lambda p, text: _parse_frontend_file(text, p.relative_to(repo_root).as_posix())):
        for url, entries in found.items():
            frontend_calls.setdefault(url, []).extend(entries)
    return frontend_calls


def build_endpoint_mapping(repo_root: Path, out_file: Path) -> Dict[str, dict]:
    controllers = parse_controllers(repo_root, out_file.with_name("endpoint_controller_files.json"))
    webapp_dirs = find_webapp_dirs(repo_root)
    frontend_calls = parse_frontend_calls(repo_root, webapp_dirs, out_file.with_name("endpoint_frontend_files.json"))

    integrated: Dict[str, dict] = {}
    for ep in set(controllers.keys()) | set(frontend_calls.keys()):
        ctrls = controllers.get(ep, [])
        fronts = frontend_calls.get(ep, [])
        if not ctrls and "/" in ep:
            ctrls = controllers.get(ep.split("/")[-1], [])
        integrated[ep] = {
            "endpoint": ep,
            "controllers": ctrls,
            "frontend_callers": fronts,
        }

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(integrated, indent=2, ensure_ascii=False), encoding="utf-8")
    return integrated
