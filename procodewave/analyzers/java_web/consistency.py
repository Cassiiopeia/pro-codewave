"""Missed-change checks: companion calls, unused DTO getters"""
import re
from pathlib import Path
from procodewave.git_ops import read_repo_lines
from procodewave.i18n import t
from typing import Dict, List, Optional, Tuple
from .source import _git_grep_working_and_tracked

_JAVA_SIMPLE_METHOD_RE = re.compile(r"^\s*(?:public|private|protected)\s[^;=()]*?\b(\w+)\s*\([^;]*$")


_NOARG_GETTER_RE = re.compile(r"\.(get[A-Z]\w*)\(\)")


def _camel_words(name: str) -> set:
    return {w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)}


def _is_query_builder(receiver: str, name: str) -> bool:
    """Builds MyBatis Example/Criteria query conditions (changes no data)"""
    return name == "createCriteria" or receiver.lower().endswith(("example", "criteria"))


def check_companion_call_inconsistencies(diff_text: str, repo_root: Path, commit_hash: Optional[str]) -> List[dict]:
    inconsistencies: List[dict] = []
    companion_rules = []
    current_file = None
    current_line_no = 1
    method_call_re = re.compile(r"\b([a-zA-Z0-9_]+\s*\.\s*[a-zA-Z0-9_]+)\s*\(")
    ignored_b_receivers = {
        "logger", "log", "system", "e", "ex", "err", "throwable", "commonutil", "string",
        "integer", "long", "boolean", "math", "arrays", "collections", "objects", "sb",
        "stringbuffer", "stringbuilder", "pstmt", "stmt", "rs", "conn", "dbconn", "this",
        "super", "driver", "loadeddriver", "drivermanager", "props", "p", "properties",
        "json", "jsonobj", "jsonobject", "jsonarray", "arguments", "argumentsjson", "thread",
    }
    ignored_a_methods = {
        "setretrycount", "setretry", "setretryinterval", "setconnectfailmessage",
        "setconnectfaildetailmessage", "setprocessresult", "setupdatedcolumn",
        "seterrormsg", "setresult", "setvalue", "setproperty", "setstring", "setint",
        "setlong", "setboolean", "setautocommit", "setname", "setdatabasename",
    }
    file_cache: Dict[str, List[str]] = {}

    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            current_file = line.split()[-1].lstrip("b/")
            current_line_no = 1
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            if m:
                current_line_no = int(m.group(1))
        elif line.startswith("+") and not line.startswith("+++"):
            code_line = line[1:].strip()
            if code_line and not code_line.startswith(("//", "*")) and current_file and current_file.endswith(".java"):
                m_b = method_call_re.search(code_line)
                if m_b:
                    b_expr = re.sub(r"\s+", "", m_b.group(1))
                    b_recv, b_name = b_expr.split(".", 1)
                    is_valid_b = (
                        not _is_query_builder(b_recv, b_name)
                        and b_recv.lower() not in ignored_b_receivers
                        and not b_name.startswith(("set", "get", "is", "to", "valueOf", "format", "replace", "contains", "equals", "append", "add", "put"))
                        and (
                            _camel_words(b_recv) & {"dao", "service", "manager", "log", "audit", "history"}
                            or _camel_words(b_name) & {"log", "audit", "history", "notify", "send", "insert", "update", "delete", "save", "sync", "publish"}
                        )
                    )
                    if is_valid_b:
                        if current_file not in file_cache:
                            file_cache[current_file] = read_repo_lines(repo_root, current_file, commit_hash)
                        flines = file_cache[current_file]
                        target_idx = current_line_no - 1
                        for offset in range(1, 20):
                            p_idx = target_idx - offset
                            if 0 <= p_idx < len(flines):
                                p_code = flines[p_idx].strip()
                                if re.search(r"\bcatch\s*\(", p_code):
                                    break
                                for m_a in method_call_re.finditer(p_code):
                                    a_expr = re.sub(r"\s+", "", m_a.group(1))
                                    a_recv, a_name = a_expr.split(".", 1)
                                    is_core_setter = a_name.startswith("set") and re.search(
                                        r"(?:\bif\s*\(|=|\breturn)\s*!?\s*" + re.escape(a_recv) + r"\s*\.\s*" + re.escape(a_name) + r"\s*\(",
                                        p_code,
                                    )
                                    if (
                                        (is_core_setter or any(a_name.startswith(p) for p in ("update", "insert", "delete", "create", "exec", "change")))
                                        and a_name.lower() not in ignored_a_methods
                                        and a_recv.lower() not in ignored_b_receivers
                                        and a_name != b_name
                                        and not _is_query_builder(a_recv, a_name)
                                    ):
                                        companion_rules.append((current_file, a_name, b_expr, a_expr))
            current_line_no += 1
        elif not line.startswith("-"):
            current_line_no += 1

    for rel_file, core_m, comp_call, full_core in set(companion_rules):
        flines = file_cache.get(rel_file, [])
        if not flines:
            continue
        comp_short = comp_call.split(".")[-1]
        matched_count = 0
        candidates = []
        for idx, ln in enumerate(flines):
            if f"{core_m}(" in ln and not any(kw in ln for kw in ("boolean ", "void ", "public ", "protected ", "private ", "class ", "interface ")):
                has_comp = False
                brace_depth = 0
                for offset in range(1, 18):
                    if idx + offset < len(flines):
                        next_l = flines[idx + offset]
                        if comp_short in next_l:
                            has_comp = True
                            break
                        brace_depth += next_l.count("{") - next_l.count("}")
                        if brace_depth < 0 and "else" not in next_l and "catch" not in next_l:
                            break
                if has_comp:
                    matched_count += 1
                else:
                    branch = t("another branch in the same file")
                    for b_off in range(1, 35):
                        if idx - b_off >= 0:
                            prev_l = flines[idx - b_off].strip()
                            if any(kw in prev_l for kw in ("else if", "if", "case ", "switch")):
                                branch = prev_l
                                break
                    candidates.append(
                        {
                            "file": rel_file,
                            "line": idx + 1,
                            "core_call": full_core,
                            "missing_call": comp_call,
                            "branch": branch,
                            "snippet": ln.strip(),
                        }
                    )
        # not a convention when fewer places have the pair than lack it
        if matched_count >= 1 and matched_count >= len(candidates):
            inconsistencies.extend(candidates)

    seen = set()
    unique = []
    for inc in inconsistencies:
        k = f"{inc['file']}:{inc['line']}:{inc['missing_call']}"
        if k not in seen:
            seen.add(k)
            unique.append(inc)
    return unique


def _sibling_methods_missing(java_src: str, getter_name: str, min_shared: int = 5, ratio: float = 0.6) -> List[Tuple[str, int]]:
    lines = java_src.splitlines()
    starts = [(i, m.group(1)) for i, ln in enumerate(lines) if (m := _JAVA_SIMPLE_METHOD_RE.match(ln))]
    methods = []
    for k, (i, name) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        methods.append((name, i + 1, set(_NOARG_GETTER_RE.findall("\n".join(lines[i:end])))))
    shared = set()
    for _, _, g in methods:
        if getter_name in g:
            shared |= g - {getter_name}
    if len(shared) < min_shared:
        return []
    return [(name, line) for name, line, g in methods if getter_name not in g and len(g & shared) >= max(min_shared, ratio * len(shared))]


def check_unused_dto_getters(
    diff_text: str, repo_root: Path, commit_hash: Optional[str], readers_out: Optional[List[dict]] = None
) -> List[dict]:
    unread_getters: List[dict] = []
    current_file = None
    getter_re = re.compile(r"public\s+[\w<>\[\],\s]+\s+(get[A-Z][a-zA-Z0-9_]*)\s*\(\s*\)")
    dto_keywords = ("Command.java", "Dto.java", "DTO.java", "VO.java", "Vo.java", "Bean.java")
    dto_getters = []
    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            current_file = line.split()[-1].lstrip("b/")
        elif line.startswith("+") and not line.startswith("+++"):
            if current_file and any(k in current_file for k in dto_keywords):
                m = getter_re.search(line)
                if m:
                    dto_getters.append((current_file, m.group(1)))
    if not dto_getters:
        return unread_getters

    unique_getters = sorted(set(dto_getters))
    getter_names = sorted({g for _, g in unique_getters})
    matched_by_getter: Dict[str, set] = {g: set() for g in getter_names}

    for i in range(0, len(getter_names), 60):
        batch = getter_names[i : i + 60]
        pat = "(" + "|".join(re.escape(g) for g in batch) + r")\("
        call_re = re.compile(pat)
        for f_part, content in _git_grep_working_and_tracked(repo_root, pat, ["*.java", "*.jsp", "*.js", "*.xml"], commit_hash):
            for m in call_re.finditer(content):
                matched_by_getter[m.group(1)].add(f_part)

    zero_fields = {}
    for dto_file, gname in unique_getters:
        readers = [mf for mf in matched_by_getter[gname] if mf != dto_file]
        if not readers:
            zero_fields[gname[3:4].lower() + gname[4:]] = True

    matched_by_field: Dict[str, set] = {fn: set() for fn in zero_fields}
    flist = sorted(zero_fields.keys())
    for i in range(0, len(flist), 60):
        batch = flist[i : i + 60]
        pat = rf'[#\$]\{{[^\}}]*\b({"|".join(re.escape(fn) for fn in batch)})\b'
        prop_re = re.compile(pat)
        for f_part, content in _git_grep_working_and_tracked(repo_root, pat, ["*.xml", "*.jsp", "*.js"], commit_hash):
            for m in prop_re.finditer(content):
                matched_by_field[m.group(1)].add(f_part)

    for dto_file, gname in unique_getters:
        field_name = gname[3:4].lower() + gname[4:]
        reader_files = sorted(mf for mf in matched_by_getter[gname] if mf != dto_file)
        if readers_out is not None:
            siblings = []
            for rf in reader_files:
                if rf.endswith(".java"):
                    src = "\n".join(read_repo_lines(repo_root, rf, commit_hash))
                    siblings += [{"file": rf, "method": name, "line": ln} for name, ln in _sibling_methods_missing(src, gname)]
            readers_out.append({"dto_file": dto_file, "getter_name": gname, "readers": reader_files, "siblings_missing": siblings})

        count = len(reader_files) or len(matched_by_field.get(field_name, set()))
        if count == 0:
            unread_getters.append(
                {
                    "dto_file": dto_file,
                    "getter_name": gname,
                    "field_name": field_name,
                    "message": t("New DTO field '{field}' ({getter}) has no caller (no read, export etc.).",
                                 field=field_name, getter=gname),
                }
            )
    return unread_getters
