#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Static analyzer for developer pre-commit / commit impact inspection.
Combines SQL/Endpoint/Joern cached indexes with live working-tree git grep,
sibling file call-asymmetry & constant audit, and Tier-1 defect/security lints.
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from procodewave.git_ops import find_webapp_dirs, read_repo_lines, run_git
from procodewave.joern_indexer import load_joern_callers

JAVA_CONTROL_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "try", "finally", "else",
    "new", "return", "throw", "throws", "synchronized", "assert", "super", "this",
    "case", "default", "do", "break", "continue",
}

_JAVA_METHOD_DECL_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|synchronized|abstract|native|default)\s+)+"
    r"(?:<[^>]+>\s+)?(?:[\w\.\[\]<>?,\s]+)\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\([^\)]*\)\s*(?:throws\s+[\w\.,\s]+)?\s*\{?"
)
_GENERIC_FUNC_DECL_RE = re.compile(
    r"^\s*(?:[\w\:\*\~<>]+\s+)+([a-zA-Z_~][a-zA-Z0-9_:~]*)\s*\([^\);]*\)\s*(?:const\s*)?(?:throws\s+[\w\.,\s]+)?\s*\{"
)
_CLASS_DECL_RE = re.compile(r"\b(?:class|interface|enum)\s+([a-zA-Z_][a-zA-Z0-9_]*)")
_JAVA_SIMPLE_METHOD_RE = re.compile(r"^\s*(?:public|private|protected)\s[^;=()]*?\b(\w+)\s*\([^;]*$")
_NOARG_GETTER_RE = re.compile(r"\.(get[A-Z]\w*)\(\)")
_OUTLINE_RE = re.compile(
    r"^\s*(?:public|protected|private|class\b|interface\b|enum\b|@RequestMapping\b|@GetMapping\b|@PostMapping\b|"
    r"<(?:select|insert|update|delete|sql|bean|mvc:mapping)\b|function\s+[A-Za-z0-9_$]+|(?:var|let|const)\s+[A-Za-z0-9_$]+\s*=\s*function)"
)
_CALL_TOKEN_RE = re.compile(r"\b([a-z][A-Za-z0-9_]*\.[a-z][A-Za-z0-9_]*)\s*\(")
_CONST_TOKEN_RE = re.compile(r"\b((?:[A-Z][A-Za-z0-9_]*\.)?[A-Z][A-Z0-9_]{3,})\b")
_NOISE_OBJ_RE = re.compile(r"^(?:logger|log|System|String|Integer|Long|Boolean|Math|Arrays|Collections|Objects|DateUtil|Map|List|Set)\.")
_NOISE_CONST_SET = {"TRUE", "FALSE", "NULL", "UTF_8", "POST", "GET", "JSON", "HTTP", "HTTPS", "UUID", "VARCHAR", "INTEGER", "TIMESTAMP"}
_SKIP_AUDIT_PATH_RE = re.compile(r"(?:^|/)(?:tools|mock|fixture|testdata|test)(?:/|$)", re.I)


def load_json_cache(cache_dir: Path) -> Tuple[dict, dict]:
    sql_map, ep_map = {}, {}
    sql_file = cache_dir / "sql_mapping.json"
    ep_file = cache_dir / "endpoint_mapping.json"
    if sql_file.exists():
        try:
            sql_map = json.loads(sql_file.read_text(encoding="utf-8"))
        except Exception:
            sql_map = {}
    if ep_file.exists():
        try:
            ep_map = json.loads(ep_file.read_text(encoding="utf-8"))
        except Exception:
            ep_map = {}
    return sql_map, ep_map


def find_enclosing_method(file_lines: List[str], line_no: int, file_path: str = "") -> str:
    if not file_lines:
        return ""
    is_cpp = file_path.endswith((".c", ".cpp", ".cc", ".h", ".hpp"))
    start_idx = min(max(0, line_no - 1), len(file_lines) - 1)
    for i in range(start_idx, -1, -1):
        stripped = file_lines[i].strip()
        if not stripped or stripped.startswith(("//", "*", "/*", "@")):
            continue
        if stripped.endswith(";") and "{" not in stripped:
            continue
        if any(op in stripped for op in ("=", "logger.", "log.", "System.out", "return ")):
            continue
        joined = stripped
        if i + 1 < len(file_lines) and "{" not in stripped and not stripped.endswith(";"):
            joined = stripped + " " + file_lines[i + 1].strip()
        if not is_cpp:
            m_java = _JAVA_METHOD_DECL_RE.match(joined)
            if m_java:
                m_name = m_java.group(1)
                if m_name not in JAVA_CONTROL_KEYWORDS and not _CLASS_DECL_RE.search(joined):
                    return m_name
        m_gen = _GENERIC_FUNC_DECL_RE.match(joined)
        if m_gen:
            m_name = m_gen.group(1).split("::")[-1].lstrip("~")
            if m_name not in JAVA_CONTROL_KEYWORDS and not _CLASS_DECL_RE.search(joined):
                return m_name
        if _CLASS_DECL_RE.search(stripped):
            break
    return ""


def get_sql_id_for_line(repo_root: Path, xml_rel: str, line_no: int, commit_hash: Optional[str]) -> str:
    lines = read_repo_lines(repo_root, xml_rel, commit_hash)
    if not lines:
        return ""
    tag_re = re.compile(r'<(?:select|insert|update|delete|statement)[^>]+id=["\']([^"\']+)["\']', re.IGNORECASE)
    for i in range(min(line_no - 1, len(lines) - 1), -1, -1):
        m = tag_re.search(lines[i])
        if m:
            return m.group(1)
        if "<sqlMap" in lines[i] or "<mapper" in lines[i]:
            break
    return ""


def parse_diff_changes(repo_root: Path, diff_text: str, commit_hash: Optional[str] = None) -> List[dict]:
    changes: List[dict] = []
    current_file = None
    current_new_line = 1
    current_old_line = 1
    seen_keys = set()
    new_cache: Dict[str, List[str]] = {}
    old_cache: Dict[str, List[str]] = {}
    code_exts = (".java", ".c", ".cpp", ".cc", ".h", ".hpp")

    old_rev = f"{commit_hash}^1" if commit_hash else "HEAD"

    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            parts = line.split()
            current_file = parts[-1].lstrip("b/")
        elif line.startswith("@@"):
            m = re.search(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if m:
                current_old_line = int(m.group(1))
                current_new_line = int(m.group(2))
        elif line.startswith("+") and not line.startswith("+++"):
            if current_file:
                code_str = line[1:].strip()
                if current_file.endswith(".xml"):
                    sql_id = get_sql_id_for_line(repo_root, current_file, current_new_line, commit_hash)
                    key = f"xml:{current_file}:{sql_id}"
                    if sql_id and key not in seen_keys:
                        seen_keys.add(key)
                        changes.append({"file": current_file, "context": code_str, "method": "", "xml_id": sql_id})
                elif current_file.endswith(code_exts):
                    if code_str and not code_str.startswith(("//", "*", "/*", "import ", "package ", "#include")):
                        if current_file not in new_cache:
                            new_cache[current_file] = read_repo_lines(repo_root, current_file, commit_hash)
                        m_name = find_enclosing_method(new_cache[current_file], current_new_line, current_file)
                        if m_name and m_name not in JAVA_CONTROL_KEYWORDS:
                            key = f"code:{current_file}:{m_name}"
                            if key not in seen_keys:
                                seen_keys.add(key)
                                changes.append({"file": current_file, "context": code_str, "method": m_name, "xml_id": ""})
                elif current_file.endswith((".jsp", ".js")):
                    key = f"front:{current_file}"
                    if key not in seen_keys:
                        seen_keys.add(key)
                        changes.append({"file": current_file, "context": code_str, "method": "", "xml_id": ""})
            current_new_line += 1
        elif line.startswith("-") and not line.startswith("---"):
            if current_file:
                code_str = line[1:].strip()
                if current_file.endswith(".xml"):
                    sql_id = get_sql_id_for_line(repo_root, current_file, current_old_line, old_rev)
                    key = f"xml:{current_file}:{sql_id}"
                    if sql_id and key not in seen_keys:
                        seen_keys.add(key)
                        changes.append({"file": current_file, "context": code_str, "method": "", "xml_id": sql_id})
                elif current_file.endswith(code_exts):
                    if code_str and not code_str.startswith(("//", "*", "/*", "import ", "package ", "#include")):
                        if current_file not in old_cache:
                            old_cache[current_file] = read_repo_lines(repo_root, current_file, old_rev)
                        m_name = find_enclosing_method(old_cache[current_file], current_old_line, current_file)
                        if m_name and m_name not in JAVA_CONTROL_KEYWORDS:
                            key = f"code:{current_file}:{m_name}"
                            if key not in seen_keys:
                                seen_keys.add(key)
                                changes.append({"file": current_file, "context": code_str, "method": m_name, "xml_id": ""})
                elif current_file.endswith((".jsp", ".js")):
                    key = f"front:{current_file}"
                    if key not in seen_keys:
                        seen_keys.add(key)
                        changes.append({"file": current_file, "context": code_str, "method": "", "xml_id": ""})
            current_old_line += 1
        else:
            current_new_line += 1
            current_old_line += 1
    return changes


def lint_runtime_and_security(diff_text: str) -> Tuple[List[dict], List[dict]]:
    runtime_warnings: List[dict] = []
    security_warnings: List[dict] = []

    unboxing_re = re.compile(
        r"^\+\s*.*?\((boolean|int|long|double|float)\)\s*(?:[a-zA-Z0-9_\.]+\.)?getSession\(\)\.getAttribute\s*\(\s*[\"']([^\"']+)[\"']\s*\)",
        re.MULTILINE,
    )
    for m in unboxing_re.finditer(diff_text):
        runtime_warnings.append(
            {
                "type": "SESSION_NPE_UNBOXING",
                "code_snippet": m.group(0)[1:].strip(),
                "message": f"세션 속성 '{m.group(2)}'가 null일 때 ({m.group(1)}) 언박싱으로 NullPointerException(500) 위험",
            }
        )

    npe_msg_re = re.compile(
        r"^\+\s*(?!//)(.*?)\b([a-zA-Z0-9_]*[eE](?:x|xception)?)\.getMessage\(\)\.(replace|replaceAll|trim|split|toLowerCase|toUpperCase|substring|contains)\s*\(",
        re.MULTILINE,
    )
    for m in npe_msg_re.finditer(diff_text):
        ctx, var_name, fn = m.group(1), m.group(2), m.group(3)
        if f"{var_name}.getMessage() != null" not in ctx and f"null != {var_name}.getMessage()" not in ctx:
            runtime_warnings.append(
                {
                    "type": "EXCEPTION_MSG_NULL_DEREF",
                    "code_snippet": m.group(0)[1:].strip(),
                    "message": f"'{var_name}.getMessage()'가 null일 때 '.{fn}()' 체이닝으로 catch 블록 2차 NPE 위험",
                }
            )

    err_kw_re = re.compile(
        r"^\+.*?(ABSTRACTMETHODERROR|NOSUCHMETHODERROR|NOCLASSDEFFOUNDERROR|UNSUPPORTEDCLASSVERSIONERROR)",
        re.MULTILINE | re.IGNORECASE,
    )
    m_err = err_kw_re.search(diff_text)
    if m_err and "catch (Throwable" not in diff_text and "catch(Throwable" not in diff_text and "LinkageError" not in diff_text and "catch (Error" not in diff_text:
        runtime_warnings.append(
            {
                "type": "UNCAUGHT_JAVA_ERROR_FALLBACK",
                "code_snippet": m_err.group(0)[1:].strip(),
                "message": f"'{m_err.group(1)}'는 java.lang.Error 계열이므로 catch (Exception)에서 포착되지 않을 위험",
            }
        )

    if re.search(r"^\-\s*private\s+static\s+boolean\s+bLoadedDriver", diff_text, re.MULTILINE) and "DynamicLoadJdbcDriver(" in diff_text:
        runtime_warnings.append(
            {
                "type": "CLASSLOADER_DRIVER_LEAK",
                "code_snippet": "DynamicLoadJdbcDriver(...)",
                "message": "정적 드라이버 로딩 플래그 제거로 연결마다 URLClassLoader/DriverManager 누수 위험",
            }
        )

    # Security & runtime hints on added lines
    current_file = ""
    current_line = 1
    sqli_re = re.compile(r"(\$[a-zA-Z0-9_.]+\$|\$\{[a-zA-Z0-9_.]+\})")
    hit_fields_cast_re = re.compile(r"\(\s*String\s*\)\s*[a-zA-Z0-9_]+\s*\.\s*fields\(\)\s*\.\s*get\s*\(")
    gfs_root_re = re.compile(r"\bServerCfg\.getPathWithGFSRoot\s*\(")
    ext_proc_re = re.compile(r"\b(?:(?:SOFInfoDao|SAFDBIInfoDao|SOCInfoDao|[a-zA-Z0-9_]*dao)\s*\.\s*getData(?:WithFile)?|new\s+ProcessBuilder)\s*\(")
    null_only_path_re = re.compile(r"\bif\s*\(\s*(?:(safFilePath|safPath|filePath|fileContentPath|ret|obj)\s*==\s*null|null\s*==\s*(safFilePath|safPath|filePath|fileContentPath|ret|obj))\s*\)")
    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            current_file = line.split()[-1].lstrip("b/")
            current_line = 1
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            if m:
                current_line = int(m.group(1))
        elif line.startswith("+") and not line.startswith("+++"):
            added = line[1:].strip()
            if current_file.endswith(".java") and not current_file.endswith("Test.java") and not added.startswith(("//", "/*", "*")):
                if hit_fields_cast_re.search(added):
                    runtime_warnings.append(
                        {
                            "type": "ES_HIT_FIELDS_STRING_CAST",
                            "code_snippet": f"{current_file}:{current_line} | {added[:120]}",
                            "message": "Hit.fields().get(...)의 실제 값은 JsonData일 수 있어 (String) 캐스팅 시 ClassCastException 위험 (routing()/JsonData.to 확인 필요)",
                        }
                    )
                if gfs_root_re.search(added) and "isNotBlank" not in added:
                    runtime_warnings.append(
                        {
                            "type": "GFS_PATH_EMPTY_RISK",
                            "code_snippet": f"{current_file}:{current_line} | {added[:120]}",
                            "message": "ServerCfg.getPathWithGFSRoot()는 UseESLighten=\"1\"일 때 빈 문자열(\"\") 입력 시 charAt(0) 예외 위험 (호출 전 StringUtils.isNotBlank 확인 필요)",
                        }
                    )
                if ext_proc_re.search(added):
                    runtime_warnings.append(
                        {
                            "type": "EXTERNAL_PROC_ARG_NULL_RISK",
                            "code_snippet": f"{current_file}:{current_line} | {added[:120]}",
                            "message": "외부 프로세스/SAF 호출 인자(mailGUID·safPath·guid 등) 또는 logExportCfg가 null/blank이면 ProcessBuilder.start() NPE 위험",
                        }
                    )
                m_null = null_only_path_re.search(added)
                if m_null:
                    vname = m_null.group(1) or m_null.group(2)
                    runtime_warnings.append(
                        {
                            "type": "NULL_ONLY_CHECK_ON_STRING_FIELD",
                            "code_snippet": f"{current_file}:{current_line} | {added[:120]}",
                            "message": f"문자열 경로/필드 '{vname}'에 == null만 검사하면 빈 문자열(\"\") 시 폴백 누락 또는 빈 경로 실행 위험 (StringUtils.isBlank 검토 필요)",
                        }
                    )
            if current_file.endswith(".xml") and not any(k in current_file.lower() for k in ("pom.xml", "web.xml", "context-", "log4j")):
                m_sqli = sqli_re.search(added)
                if m_sqli:
                    security_warnings.append(
                        {"type": "SQL_INJECTION_HINT", "location": f"{current_file}:{current_line}", "snippet": added[:140], "message": f"SQL XML 비바인딩 치환 `{m_sqli.group(1)}` 사용"}
                    )
            if current_file.endswith((".jsp", ".js")) and not added.startswith(("//", "/*", "<%--")):
                if re.search(r"\.html\s*\(\s*[^)\s]", added) and "escape" not in added.lower():
                    security_warnings.append(
                        {"type": "XSS_HTML_HINT", "location": f"{current_file}:{current_line}", "snippet": added[:140], "message": "`.html(...)` 동적 DOM 삽입 (이스케이프 확인 필요)"}
                    )
            if "context-common.xml" in current_file or "web.xml" in current_file:
                if "<value>" in added and any(ext in added for ext in (".sms", ".json", ".do")):
                    security_warnings.append(
                        {"type": "AUTH_BYPASS_HINT", "location": f"{current_file}:{current_line}", "snippet": added[:140], "message": "인증/보안 필터 예외 URL 목록 변경"}
                    )
            current_line += 1
        elif not line.startswith("-"):
            current_line += 1

    return runtime_warnings, security_warnings


def _camel_words(name: str) -> set:
    return {w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)}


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
                        b_recv.lower() not in ignored_b_receivers
                        and not b_name.startswith(("get", "is", "to", "valueOf", "format", "replace", "contains", "equals", "append", "add", "put"))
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
                    branch = "동일 파일 내 다른 분기"
                    for b_off in range(1, 35):
                        if idx - b_off >= 0:
                            prev_l = flines[idx - b_off].strip()
                            if any(kw in prev_l for kw in ("else if", "if", "case ", "switch", "command.equals")):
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
        if matched_count >= 1 and candidates:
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


def _git_grep_working_and_tracked(repo_root: Path, pattern: str, path_globs: List[str], commit_hash: Optional[str]) -> List[Tuple[str, str]]:
    args = ["grep", "-I", "-E", pattern]
    if commit_hash:
        args.append(commit_hash)
    args.extend(["--", *path_globs, ":(exclude)**/node_modules/**"])
    res = run_git(repo_root, args)
    hits: List[Tuple[str, str]] = []
    prefix = f"{commit_hash}:" if commit_hash else ""
    if res.returncode == 0:
        for raw_line in res.stdout.splitlines():
            line = raw_line[len(prefix):] if prefix and raw_line.startswith(prefix) else raw_line
            if ":" in line:
                f_part, content_part = line.split(":", 1)
                hits.append((f_part.strip().replace("\\", "/"), content_part))
    return hits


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
                    "message": f"신규 DTO 필드 '{field_name}'({gname})가 추가되었으나 조회/내보내기 등 호출처가 0건입니다.",
                }
            )
    return unread_getters


def check_duplicate_handler_key_inconsistency(diff_text: str, repo_root: Path, commit_hash: Optional[str]) -> List[dict]:
    inconsistencies: List[dict] = []
    key_re = re.compile(r'oKey=["\']([a-zA-Z0-9_]+)["\']')
    key_dirs: Dict[str, set] = {}
    current_file = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            current_file = line.split()[-1].lstrip("b/").replace("\\", "/")
        elif line.startswith("+") and not line.startswith("+++") and current_file:
            parent = current_file.rsplit("/", 1)[0] if "/" in current_file else ""
            for m in key_re.finditer(line):
                key_dirs.setdefault(m.group(1), set()).add(parent)
    if not key_dirs:
        return inconsistencies

    jsp_files: List[Path] = []
    for wdir in find_webapp_dirs(repo_root):
        vdir = wdir / "view"
        sroot = vdir if vdir.exists() else wdir
        jsp_files.extend(sroot.glob("**/*.jsp"))
    if not jsp_files:
        return inconsistencies

    fn_re = re.compile(r"function\s+(fn_SetSearchToDetail)\s*\([^\)]*\)\s*\{", re.IGNORECASE)
    implementations = []
    for jf in jsp_files:
        rel_path = str(jf.relative_to(repo_root)).replace("\\", "/")
        flines = read_repo_lines(repo_root, rel_path, commit_hash)
        for idx, ln in enumerate(flines, 1):
            m_fn = fn_re.search(ln)
            if m_fn:
                end = idx
                while end < len(flines) and end < idx + 80:
                    if end > idx and re.match(r"\s*function\s+", flines[end]):
                        break
                    end += 1
                implementations.append((rel_path, idx, m_fn.group(1), "\n".join(flines[idx - 1 : end])))

    for key_name, updated_dirs in key_dirs.items():
        has_imps = [imp for imp in implementations if key_name in imp[3] and (imp[0].rsplit("/", 1)[0] if "/" in imp[0] else "") in updated_dirs]
        if not has_imps:
            has_imps = [imp for imp in implementations if key_name in imp[3]]
        if not has_imps:
            continue
        scope_dirs = {imp[0].rsplit("/", 1)[0] for imp in has_imps if "/" in imp[0]} | updated_dirs
        for m_path, m_line, m_fn, body in implementations:
            pdir = m_path.rsplit("/", 1)[0] if "/" in m_path else ""
            if key_name not in body and pdir in scope_dirs and ('oKey ==' in body or 'oKey==' in body or '.attr("oKey")' in body or ".attr('oKey')" in body):
                inconsistencies.append(
                    {
                        "key_name": key_name,
                        "handler_func": m_fn,
                        "updated_file": has_imps[0][0],
                        "missing_file": m_path,
                        "missing_line": m_line,
                        "message": f"신규 키 oKey='{key_name}'가 '{has_imps[0][0]}'의 {m_fn}에는 반영되었으나 복제본 '{m_path}:{m_line}'에 누락됨",
                    }
                )
    return inconsistencies


def find_parent_jsp_guard_conditions(repo_root: Path, target_fragment_name: str, commit_hash: Optional[str]) -> List[dict]:
    frag_name = target_fragment_name.split("/")[-1]
    guards: List[dict] = []
    for wdir in find_webapp_dirs(repo_root):
        vdir = wdir / "view"
        sroot = vdir if vdir.exists() else wdir
        for jf in sroot.glob("**/*.jsp"):
            rel_path = str(jf.relative_to(repo_root)).replace("\\", "/")
            lines = read_repo_lines(repo_root, rel_path, commit_hash)
            for idx, ln in enumerate(lines, 1):
                if frag_name in ln and ("c:import" in ln or "jsp:include" in ln or "<%@ include" in ln):
                    guard_cond, guard_line, depth = None, None, 0
                    for i in range(idx - 2, max(-1, idx - 40), -1):
                        prev = lines[i].strip()
                        if "</c:if>" in prev or "</c:when>" in prev:
                            depth += 1
                        m_if = re.search(r'<c:(?:if|when)\s+test=[\'"]([^\'"]+)[\'"]', prev)
                        if m_if:
                            if depth == 0:
                                guard_cond = m_if.group(1)
                                guard_line = i + 1
                                break
                            depth -= 1
                    guards.append({"parent_file": rel_path, "import_line": idx, "guard_condition": guard_cond, "guard_line": guard_line})
    return guards


def find_dynamic_callers(
    method_name: str, origin_file: str, repo_root: Path, commit_hash: Optional[str] = None, max_hops: int = 2
) -> List[str]:
    if not method_name or method_name in JAVA_CONTROL_KEYWORDS or len(method_name) < 3:
        return []
    very_common = {
        "getConnection", "closeConnection", "executeUpdate", "executeQuery",
        "run", "init", "start", "stop", "main", "toString", "getProperties",
    }
    callers: List[str] = []
    seen = set()
    file_cache: Dict[str, List[str]] = {}
    origin_class = Path(origin_file).stem if origin_file and origin_file != "user_specified" else ""

    def search_hop(target_m: str, cur_file: str, cur_class: str) -> List[Tuple[str, str, str]]:
        hop_res: List[Tuple[str, str, str]] = []
        pattern = rf"\b{re.escape(target_m)}\s*\("
        cmd = ["grep", "-n", "-I", "-E", pattern]
        if commit_hash:
            cmd.append(commit_hash)
        cmd.extend(["--", "*.java", "*.c", "*.cpp", "*.cc", "*.h", "*.hpp", ":(exclude)**/node_modules/**"])
        res = run_git(repo_root, cmd)
        if res.returncode != 0:
            return hop_res
        call_re = re.compile(pattern)
        prefix = f"{commit_hash}:" if commit_hash else ""
        for raw_line in res.stdout.splitlines():
            line = raw_line[len(prefix):] if prefix and raw_line.startswith(prefix) else raw_line
            parts = line.split(":", 2)
            if len(parts) < 3:
                continue
            rel_path, line_str, snippet = parts[0], parts[1], parts[2].strip()
            if snippet.startswith(("//", "*", "/*")):
                continue
            clean_snip = re.sub(r'"(?:\\.|[^"\\])*"', '""', re.sub(r"//.*$", "", snippet))
            if not call_re.search(clean_snip):
                continue
            if re.match(r"^(?:public|protected|private|static|abstract|synchronized|final|void|boolean|int|long|String)\b", clean_snip) and "." not in clean_snip.split("(")[0]:
                continue
            try:
                line_no = int(line_str)
            except ValueError:
                continue
            if rel_path not in file_cache:
                file_cache[rel_path] = read_repo_lines(repo_root, rel_path, commit_hash)
            flines = file_cache[rel_path]
            if target_m in very_common and cur_class and rel_path != cur_file:
                if cur_class not in "\n".join(flines[:120]):
                    continue
            enc = find_enclosing_method(flines, line_no, rel_path)
            if not enc or (rel_path == cur_file and enc == target_m):
                continue
            dedup_key = f"{rel_path}::{enc}"
            if dedup_key not in seen:
                seen.add(dedup_key)
                entry = f"{Path(rel_path).name} :: {enc} (line {line_no})"
                hop_res.append((entry, enc, rel_path))
                if len(hop_res) >= 20:
                    break
        return hop_res

    hop1 = search_hop(method_name, origin_file, origin_class)
    for c_entry, _, _ in hop1:
        callers.append(c_entry)
    if max_hops >= 2:
        for c_entry, c_method, c_file in hop1[:6]:
            if c_method not in very_common:
                hop2 = search_hop(c_method, c_file, Path(c_file).stem)
                for h2_entry, _, _ in hop2[:4]:
                    chained = f"{c_entry} -> {h2_entry}"
                    if chained not in callers:
                        callers.append(chained)
    return callers


def find_controller_endpoints(controller_or_method: str, ep_map: dict) -> List[dict]:
    parts = controller_or_method.split("->")[-1].split("::")
    raw_method = parts[-1].strip() if len(parts) > 1 else controller_or_method.strip()
    target_method = re.sub(r"\s*\(line\s+\d+\).*$", "", raw_method).strip()
    target_class = parts[0].split("\\")[-1].split("/")[-1].replace(".java", "").strip() if len(parts) > 1 else ""
    matched: List[dict] = []
    for ep, data in ep_map.items():
        for ctrl in data.get("controllers", []):
            c_class = ctrl.get("class_name", "")
            c_method = ctrl.get("method", "")
            if (target_method and target_method.lower() == c_method.lower()) or (
                target_class and target_class in c_class and (target_method in c_method or not target_method)
            ):
                matched.append(
                    {
                        "endpoint": ep,
                        "controller": f"{c_class}::{c_method}",
                        "controller_file": ctrl.get("controller_file", ""),
                        "frontend_callers": data.get("frontend_callers", []),
                    }
                )
    return matched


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


def analyze_changes(
    repo_root: Path,
    cache_dir: Path,
    diff_text: str,
    target_label: str,
    commit_hash: Optional[str] = None,
) -> Dict[str, Any]:
    sql_map, ep_map = load_json_cache(cache_dir)
    joern_callers = load_joern_callers(cache_dir)

    changed_files = sorted(set(re.findall(r"(?m)^diff --git a/\S+ b/(\S+)", diff_text or "")))
    runtime_warnings, security_warnings = lint_runtime_and_security(diff_text)
    call_inconsistencies = check_companion_call_inconsistencies(diff_text, repo_root, commit_hash)
    dto_readers: List[dict] = []
    unread_dto_getters = check_unused_dto_getters(diff_text, repo_root, commit_hash, dto_readers)
    handler_key_inconsistencies = check_duplicate_handler_key_inconsistency(diff_text, repo_root, commit_hash)
    diff_changes = parse_diff_changes(repo_root, diff_text, commit_hash)
    sibling_audit = run_sibling_and_constant_audit(repo_root, diff_text, changed_files, commit_hash)
    outlines = build_changed_outlines(repo_root, changed_files, commit_hash)

    targets: List[Tuple[str, str, str]] = []
    seen_filter_files = set()
    for ch in diff_changes:
        f = ch["file"]
        if not f:
            continue
        if not f.endswith((".jsp", ".js")) and any(kw in f.lower() for kw in ("filter", "interceptor", "web.xml")):
            if f not in seen_filter_files:
                seen_filter_files.add(f)
                targets.append(("filter_config", f, f))
        elif f.endswith(".xml") and ch["xml_id"]:
            targets.append(("sql", ch["xml_id"], f))
        elif ch["method"]:
            targets.append(("method", ch["method"], f))
        elif f.endswith((".js", ".jsp")):
            targets.append(("frontend", f, f))

    if len(targets) > 40:
        prio = {"filter_config": 0, "sql": 1, "method": 2, "frontend": 3}
        targets = sorted(targets, key=lambda t: prio.get(t[0], 9))[:40]

    visited_methods = set()
    impact_paths: List[dict] = []

    for t_type, t_val, t_file in targets:
        item: Dict[str, Any] = {
            "origin_type": t_type,
            "origin_name": t_val,
            "origin_file": t_file,
            "sql_info": None,
            "backend_callers": [],
            "joern_caller_count": 0,
            "impacted_controllers": [],
            "impacted_views": [],
            "parent_guards": [],
        }

        if t_type == "sql":
            sql_data = sql_map.get(t_val)
            if not sql_data:
                for k, v in sql_map.items():
                    if k.endswith(f".{t_val}") or v.get("id") == t_val:
                        sql_data = v
                        break
            if sql_data:
                item["sql_info"] = {
                    "query_key": sql_data.get("query_key"),
                    "query_type": sql_data.get("query_type"),
                    "tables": sql_data.get("tables", []),
                    "xml_file": sql_data.get("xml_file"),
                }
                for caller in sql_data.get("dao_callers", []):
                    m_name = caller.get("method")
                    if m_name and m_name not in visited_methods:
                        visited_methods.add(m_name)
                        targets.append(("method", m_name, caller.get("java_file", "")))
            else:
                for jf_rel, content in _git_grep_working_and_tracked(repo_root, re.escape(t_val), ["*.java"], commit_hash):
                    flines = read_repo_lines(repo_root, jf_rel, commit_hash)
                    for idx, ln in enumerate(flines, 1):
                        if t_val in ln:
                            dao_m = find_enclosing_method(flines, idx, jf_rel)
                            if dao_m and dao_m not in visited_methods:
                                visited_methods.add(dao_m)
                                targets.append(("method", dao_m, jf_rel))
                            break

        elif t_type == "method":
            j_callers = list(joern_callers.get(t_val, []))
            item["joern_caller_count"] = len(j_callers)
            d_callers = find_dynamic_callers(t_val, t_file, repo_root, commit_hash=commit_hash, max_hops=2)
            merged_callers = list(j_callers)
            for dc in d_callers:
                if dc not in merged_callers:
                    merged_callers.append(dc)
            item["backend_callers"] = merged_callers

            for c in merged_callers:
                if "Controller" in c:
                    if c not in item["impacted_controllers"]:
                        item["impacted_controllers"].append(c)
                    for link in find_controller_endpoints(c, ep_map):
                        for fc in link.get("frontend_callers", []):
                            v_entry = {
                                "endpoint": link["endpoint"],
                                "file": fc["file"],
                                "line": fc["line"],
                                "snippet": fc.get("code_snippet", ""),
                            }
                            if v_entry not in item["impacted_views"]:
                                item["impacted_views"].append(v_entry)
                elif any(kw in c for kw in ("Thread", "Daemon", "Scheduler", "Schedule", "Main", "Runner", "Job")):
                    if c not in item["impacted_controllers"]:
                        item["impacted_controllers"].append(c)

        elif t_type == "frontend":
            item["origin_type"] = "FRONTEND_UI"
            norm_tf = t_file.replace("\\", "/")
            item["parent_guards"] = find_parent_jsp_guard_conditions(repo_root, norm_tf, commit_hash)
            for ep, data in ep_map.items():
                for fc in data.get("frontend_callers", []):
                    if norm_tf in fc.get("file", "") or fc.get("file", "") in norm_tf:
                        for ctrl in data.get("controllers", []):
                            cs = f"{ctrl.get('class_name')}::{ctrl.get('method')}"
                            if cs not in item["impacted_controllers"]:
                                item["impacted_controllers"].append(cs)
                        item["impacted_views"].append(
                            {"endpoint": ep, "file": t_file, "line": fc.get("line", 1), "snippet": fc.get("code_snippet", "")}
                        )
                        break

        elif t_type == "filter_config":
            url_hits = sorted(set(re.findall(r'([a-zA-Z0-9_\.-]+\.(?:do|action|json|jsp|html|api))', diff_text, re.I)))
            item["impacted_views"].append(
                {
                    "endpoint": "/* (Global Filter / Interceptor)",
                    "file": t_file,
                    "line": 1,
                    "snippet": f"공통 필터/인터셉터 변경 (연관 URL {len(url_hits)}개 탐지: {', '.join(url_hits[:5])})",
                }
            )

        impact_paths.append(item)

    return {
        "target": target_label,
        "repo": repo_root.name,
        "repo_root": str(repo_root),
        "cache_dir": str(cache_dir),
        "has_sql_index": bool(sql_map),
        "has_endpoint_index": bool(ep_map),
        "has_joern_index": bool(joern_callers),
        "changed_files": changed_files,
        "changed_items": diff_changes,
        "runtime_warnings": runtime_warnings,
        "security_warnings": security_warnings,
        "call_inconsistencies": call_inconsistencies,
        "unread_dto_getters": unread_dto_getters,
        "dto_getter_readers": dto_readers,
        "handler_key_inconsistencies": handler_key_inconsistencies,
        "sibling_audit": sibling_audit,
        "outlines": outlines,
        "impact_paths": impact_paths,
    }


def format_markdown_report(report: Dict[str, Any], index_warning: str = "") -> str:
    md: List[str] = [
        f"# ProCodeWave 로컬 영향도 및 정적 분석 리포트",
        f"- **저장소**: `{report['repo']}` (`{report['repo_root']}`)",
        f"- **분석 대상**: `{report['target']}`",
        f"- **인덱스 상태**: SQL={'OK' if report['has_sql_index'] else 'MISSING'}, Endpoint={'OK' if report['has_endpoint_index'] else 'MISSING'}, Joern={'OK' if report['has_joern_index'] else 'FALLBACK(git grep)'}",
    ]
    if index_warning:
        md.append(f"- **안내**: {index_warning}")
    md.append(f"- **변경 파일 ({len(report['changed_files'])}개)**: {', '.join(f'`{f}`' for f in report['changed_files'][:20]) or '(없음)'}")
    md.append("")

    if report["runtime_warnings"]:
        md.append("## [정적 경고] 런타임 NPE / Error / 누수 의심")
        for w in report["runtime_warnings"]:
            md.append(f"- **{w['type']}**: {w['message']}")
            md.append(f"  - 코드: `{w['code_snippet']}`")
        md.append("")

    if report["security_warnings"]:
        md.append("## [정적 경고] 보안 검토 필요 지점")
        for s in report["security_warnings"]:
            md.append(f"- **{s['type']}** (`{s['location']}`): {s['message']} — `{s['snippet']}`")
        md.append("")

    if report["call_inconsistencies"]:
        md.append("## [정적 경고] 동반 호출 누락 의심 (Call Inconsistency)")
        for inc in report["call_inconsistencies"]:
            md.append(f"- `{inc['file']}:{inc['line']}` ({inc['branch']}): `{inc['core_call']}` 뒤 `{inc['missing_call']}` 누락 의심")
        md.append("")

    if report["unread_dto_getters"]:
        md.append("## [정적 경고] 신규 DTO Getter 미사용")
        for ug in report["unread_dto_getters"]:
            md.append(f"- `{ug['dto_file']}` `{ug['getter_name']}()`: {ug['message']}")
        md.append("")

    if report["handler_key_inconsistencies"]:
        md.append("## [정적 경고] 복제 핸들러 키 분기 누락")
        for hk in report["handler_key_inconsistencies"]:
            md.append(f"- `{hk['missing_file']}:{hk['missing_line']}` ({hk['handler_func']}): {hk['message']}")
        md.append("")

    sa = report.get("sibling_audit") or {}
    if sa.get("sibling_diffs") or sa.get("constant_refs"):
        md.append("## [감사] 형제 파일 호출 비대칭 및 상태/타입 상수 참조처")
        for grp in sa.get("sibling_diffs", []):
            md.append(f"### 그룹 `{grp['group']}`")
            for d in grp["diffs"]:
                md.append(f"- `{d['call']}()`: 있음=[{', '.join(d['present_in'])}] / **없음=[{', '.join(d['missing_in'])}]**")
        for cname, refs in sa.get("constant_refs", {}).items():
            md.append(f"- 상수 `{cname}` 참조처({len(refs)}건): " + ("; ".join(f"`{r}`" for r in refs[:4]) if refs else "(저장소 내 추가 참조 없음)"))
        md.append("")

    if report.get("outlines"):
        md.append("## [참고] 변경 파일 심볼 목차 (RepoMap)")
        for ol in report["outlines"]:
            md.append(f"- `{ol['file']}` ({ol['line_count']}줄)")
            for sym in ol["symbols"][:12]:
                md.append(f"  - {sym}")
        md.append("")

    md.append("## [영향 경로] SQL <-> Java/Joern <-> Controller <-> JSP/JS")
    if not report["impact_paths"]:
        md.append("> 탐지된 영향 경로가 없습니다.")
        return "\n".join(md)

    for idx, p in enumerate(report["impact_paths"], 1):
        md.append(f"### 경로 {idx}. [{p['origin_type'].upper()}] `{p['origin_name']}` (`{p['origin_file']}`)")
        if p.get("parent_guards"):
            for pg in p["parent_guards"]:
                cond = f"`{pg['guard_condition']}` (line {pg['guard_line']})" if pg.get("guard_condition") else "없음 (무조건 로딩)"
                md.append(f"- 부모 화면 가드: `{pg['parent_file']}:{pg['import_line']}` -> {cond}")
        if p.get("sql_info"):
            si = p["sql_info"]
            md.append(f"- SQL/테이블: `{', '.join(si['tables']) or 'None'}` ({si['query_type']}, `{si['xml_file']}`)")
        if p.get("backend_callers"):
            src_tag = f" (Joern {p['joern_caller_count']}건 포함)" if p.get("joern_caller_count") else " (git grep 동적 추적)"
            md.append(f"- 백엔드 호출자{src_tag}:")
            for c in p["backend_callers"][:8]:
                md.append(f"  - `{c}`")
            if len(p["backend_callers"]) > 8:
                md.append(f"  - *(외 {len(p['backend_callers']) - 8}건 생략)*")
        if p.get("impacted_views"):
            md.append("- 도달 화면/엔드포인트:")
            for v in p["impacted_views"][:8]:
                md.append(f"  - `[{v['endpoint']}]` `{v['file']}:{v['line']}`")
        elif p.get("impacted_controllers"):
            md.append(f"- 도달 컨트롤러/진입점: `{', '.join(p['impacted_controllers'][:8])}`")
        else:
            md.append("- 도달 화면: 직접 연결된 화면 없음 (내부 로직)")
        md.append("")

    return "\n".join(md)


_FINDING_KEYS = ("runtime_warnings", "security_warnings", "call_inconsistencies", "unread_dto_getters", "handler_key_inconsistencies")


def count_findings(report: dict) -> int:
    return sum(len(report.get(k) or []) for k in _FINDING_KEYS)


