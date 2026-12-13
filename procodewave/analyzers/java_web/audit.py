"""Call asymmetry between sibling files, constant references, symbol outlines"""
import re
from pathlib import Path
from procodewave.git_ops import read_repo_lines
from typing import Any, Dict, List, Optional
from .source import _git_grep_working_and_tracked

_OUTLINE_RE = re.compile(
    r"^\s*(?:public|protected|private|class\b|interface\b|enum\b|@RequestMapping\b|@GetMapping\b|@PostMapping\b|"
    r"<(?:select|insert|update|delete|sql|bean|mvc:mapping)\b|function\s+[A-Za-z0-9_$]+|(?:var|let|const)\s+[A-Za-z0-9_$]+\s*=\s*function)"
)


_CALL_TOKEN_RE = re.compile(r"\b([a-z][A-Za-z0-9_]*\.[a-z][A-Za-z0-9_]*)\s*\(")


_CONST_TOKEN_RE = re.compile(r"\b((?:[A-Z][A-Za-z0-9_]*\.)?[A-Z][A-Z0-9_]{3,})\b")


_NOISE_OBJ_RE = re.compile(r"^(?:logger|log|System|String|Integer|Long|Boolean|Math|Arrays|Collections|Objects|DateUtil|Map|List|Set)\.")


_NOISE_CONST_SET = {"TRUE", "FALSE", "NULL", "UTF_8", "POST", "GET", "JSON", "HTTP", "HTTPS", "UUID", "VARCHAR", "INTEGER", "TIMESTAMP"}


_SKIP_AUDIT_PATH_RE = re.compile(r"(?:^|/)(?:tools|mock|fixture|testdata|test)(?:/|$)", re.I)


def run_sibling_and_constant_audit(
    repo_root: Path, diff_text: str, changed_files: List[str], commit_hash: Optional[str] = None
) -> Dict[str, Any]:
    """Python port of sibling_and_constant_audit from procodewave-repomap.ts."""
    groups: Dict[str, List[str]] = {}
    for p in changed_files:
        norm = p.replace("\\", "/")
        if _SKIP_AUDIT_PATH_RE.search(norm):
            continue
        ext = Path(norm).suffix.lower()
        if ext not in (".java", ".jsp", ".js"):
            continue
        parent = norm.rsplit("/", 1)[0] if "/" in norm else "."
        groups.setdefault(f"{parent}/*{ext}", []).append(norm)

    sibling_diffs: List[dict] = []
    for g_key, files in groups.items():
        if len(files) < 2:
            continue
        file_calls: Dict[str, set] = {}
        all_calls: Dict[str, List[str]] = {}
        for f in files:
            lines = read_repo_lines(repo_root, f, commit_hash)
            if not lines:
                continue
            short_name = f.rsplit("/", 1)[-1]
            calls = set()
            for ln in lines:
                s = ln.strip()
                if s.startswith(("//", "*")):
                    continue
                for m in _CALL_TOKEN_RE.finditer(ln):
                    tok = m.group(1)
                    if not _NOISE_OBJ_RE.match(tok):
                        calls.add(tok)
            file_calls[short_name] = calls
            for c in calls:
                all_calls.setdefault(c, []).append(short_name)

        total = len(file_calls)
        if total < 2:
            continue
        diffs = []
        for call, present in all_calls.items():
            if 2 <= len(present) < total:
                missing = [fn for fn in file_calls if fn not in present]
                diffs.append({"call": call, "present_in": present, "missing_in": missing})
        if diffs:
            sibling_diffs.append({"group": g_key, "diffs": diffs[:25]})

    consts = set()
    for ln in diff_text.splitlines():
        if not ln.startswith("+") or ln.startswith("+++"):
            continue
        for m in _CONST_TOKEN_RE.finditer(ln):
            raw = m.group(1)
            short = raw.rsplit(".", 1)[-1]
            if short in _NOISE_CONST_SET:
                continue
            if re.match(r"^(?:STATUS_|TYPE_|POLICY_TYPE_|RESULT_|CODE_|ERR_|APPROVAL_|DECIDE_)", short):
                consts.add(short)

    const_refs: Dict[str, List[str]] = {}
    target_consts = sorted(consts)[:18]
    if target_consts:
        pat = rf"\b({'|'.join(re.escape(c) for c in target_consts)})\b"
        for f_part, content in _git_grep_working_and_tracked(repo_root, pat, ["*.java", "*.jsp", "*.js", "*.xml"], commit_hash):
            for c in target_consts:
                if c in content:
                    const_refs.setdefault(c, [])
                    if len(const_refs[c]) < 8:
                        const_refs[c].append(f"{f_part}: {content.strip()[:120]}")

    return {"sibling_diffs": sibling_diffs, "constant_refs": const_refs}


def build_changed_outlines(repo_root: Path, changed_files: List[str], commit_hash: Optional[str] = None) -> List[dict]:
    outlines: List[dict] = []
    for rel in changed_files[:18]:
        if _SKIP_AUDIT_PATH_RE.search(rel):
            continue
        lines = read_repo_lines(repo_root, rel, commit_hash)
        if not lines:
            continue
        syms = [f"{i + 1}: {ln.strip()[:120]}" for i, ln in enumerate(lines) if _OUTLINE_RE.search(ln)][:25]
        outlines.append({"file": rel, "line_count": len(lines), "symbols": syms})
    return outlines
