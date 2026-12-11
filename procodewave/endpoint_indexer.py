#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Spring Controller and Frontend JSP/JS endpoint mapping builder."""

import json
import os
import re
from pathlib import Path
from typing import Dict, List

from procodewave.git_ops import SKIP_DIRS, find_webapp_dirs, iter_repo_files

_CLASS_RM_RE = re.compile(
    r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?(?:\{([^}]+)\}|["\']([^"\']+)["\'])',
    re.DOTALL,
)
_METHOD_DECL_RE = re.compile(
    r'public\s+(?:[\w<>\[\],\s]+)\s+([a-zA-Z0-9_]+)\s*\([^\)]*\)\s*(?:throws\s+[\w\s,]+)?\s*\{'
)
_URL_PATTERN = re.compile(
    r'(?:url\s*:\s*|href\s*=\s*|action\s*=\s*|\$\.(?:post|get|ajax)\s*\(\s*|location\.href\s*=\s*)'
    r'["\']([^"\']+\.(?:sms|json|do|smsa|smsd|asms|down|popup)[^"\']*)["\']',
    re.IGNORECASE,
)
_SIMPLE_URL_PATTERN = re.compile(
    r'["\']([^"\']+\.(?:sms|json|do|smsa|asms)(?:\?[^"\']*)?)["\']',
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
    url = re.sub(r"^/?DLPCenter/", "/", url)
    url = re.sub(r"^\./+", "", url).lstrip("/")
    url = re.sub(r'["\s\+]*(?:DLPCenterCode\.)?url_prefix_\w+["\s\+]*', "", url)
    url = re.sub(r"\.\{ext:[^\}]+\}", "", url)
    base_path = re.sub(
        r"\.(?:sms|smsa|smsd|smsc|psms|pvsms|dsms|mdsms|wdsms|asms|asmsf|gjson|json|down|print|popup|nopage|dev|smsi|do)$",
        "",
        url,
        flags=re.IGNORECASE,
    )
    return base_path.strip("/")


def parse_controllers(repo_root: Path) -> Dict[str, List[dict]]:
    controllers: Dict[str, List[dict]] = {}
    for c_path in iter_repo_files(repo_root, (".java",)):
        if "controller" not in c_path.name.lower():
            continue
        rel = str(c_path.relative_to(repo_root)).replace("\\", "/")
        try:
            content = c_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if "@Controller" not in content and "@RestController" not in content:
            continue

        class_decl = re.search(r"public\s+class\s+([a-zA-Z0-9_]+)", content)
        if not class_decl:
            continue
        class_name = class_decl.group(1)
        class_prefix = ""
        c_rm = _CLASS_RM_RE.search(content[: class_decl.start()])
        if c_rm:
            class_prefix = normalize_url_path(c_rm.group(1) or c_rm.group(2) or "")

        lines = content.splitlines()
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


def parse_frontend_calls(repo_root: Path, webapp_dirs: List[Path]) -> Dict[str, List[dict]]:
    frontend_calls: Dict[str, List[dict]] = {}
    for wdir in webapp_dirs:
        if not wdir.exists():
            continue
        for root, dirs, files in os.walk(wdir):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for fname in files:
                if not fname.endswith((".js", ".jsp")):
                    continue
                f_path = Path(root) / fname
                rel = str(f_path.relative_to(repo_root)).replace("\\", "/")
                low = rel.lower()
                if any(ign in low for ign in ("/sitelib/", "/storybook/", "/plugins/", "jquery", "bootstrap", ".min.")):
                    continue
                try:
                    lines = f_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                except Exception:
                    continue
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


def build_endpoint_mapping(repo_root: Path, out_file: Path) -> Dict[str, dict]:
    controllers = parse_controllers(repo_root)
    webapp_dirs = find_webapp_dirs(repo_root)
    frontend_calls = parse_frontend_calls(repo_root, webapp_dirs)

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
