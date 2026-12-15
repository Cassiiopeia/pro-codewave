#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyBatis/iBatis SQL XML and Java DAO mapping builder for local repositories."""

import json
import re
import warnings
from pathlib import Path
from typing import Dict, List


from procodewave.i18n import t
from procodewave.core.file_cache import parse_with_cache
from procodewave.git_ops import iter_repo_files

_IGNORED_XML_NAMES = ("pom.xml", "web.xml", "decorators.xml", "sitemesh.xml", "logback.xml", "log4j")
_TAG_TYPES = ("select", "insert", "update", "delete", "statement")
_SQL_CALL_RE = re.compile(
    r'(?:dao\(\)|sqlSession|sqlMapClient|getSqlMapClientTemplate\(\))\s*\.\s*'
    r'(?:queryForObject|queryForList|selectOne|selectList|insert|update|delete)\s*\(\s*["\']([^"\']+)["\']'
)
_METHOD_DECL_RE = re.compile(
    r'(?:public|protected|private)?\s+(?:static\s+)?(?:[\w<>\[\],\s]+)\s+([a-zA-Z0-9_]+)\s*\([^\)]*\)\s*(?:throws\s+[\w\s,]+)?\s*\{'
)


def extract_tables_from_sql(sql_text: str) -> List[str]:
    # optional dependency: other commands work without it (npx run)
    try:
        import sqlparse
        from sqlparse.sql import Identifier, IdentifierList
    except ImportError:
        sqlparse = None
    clean_sql = re.sub(r'#\[?[\w\.]+\]?#', '1', sql_text)
    clean_sql = re.sub(r'\$[\w\.]+\$', '1', clean_sql)
    clean_sql = re.sub(r'#\{[\w\.]+\}', '1', clean_sql)
    clean_sql = re.sub(r'\$\{[\w\.]+\}', '1', clean_sql)
    clean_sql = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', clean_sql, flags=re.DOTALL)

    tables = set()
    try:
        for stmt in (sqlparse.parse(clean_sql) if sqlparse else []):
            from_seen = False
            into_seen = False
            update_seen = False
            for item in stmt.tokens:
                if item.is_whitespace:
                    continue
                val = item.value.upper()
                if val in ("FROM", "JOIN", "INNER JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL JOIN"):
                    from_seen, into_seen, update_seen = True, False, False
                    continue
                if val == "INTO":
                    into_seen, from_seen, update_seen = True, False, False
                    continue
                if val == "UPDATE":
                    update_seen, from_seen, into_seen = True, False, False
                    continue
                if val in ("WHERE", "GROUP BY", "HAVING", "ORDER BY", "LIMIT", "SET", "VALUES"):
                    from_seen = into_seen = update_seen = False
                    continue

                if from_seen or into_seen or update_seen:
                    if isinstance(item, IdentifierList):
                        for ident in item.get_identifiers():
                            tname = ident.get_real_name()
                            if tname:
                                tables.add(tname.upper())
                    elif isinstance(item, Identifier):
                        tname = item.get_real_name()
                        if tname:
                            tables.add(tname.upper())
                    elif item.ttype is None and not item.is_group:
                        tbl = item.value.strip().strip(",").split()[0]
                        if tbl and not tbl.startswith("(") and tbl.isidentifier():
                            tables.add(tbl.upper())
    except Exception:  # sqlparse could not read the statement: the regex scan below still finds the tables
        pass

    for t in re.findall(r'\b(?:FROM|JOIN|INTO|UPDATE)\s+([a-zA-Z0-9_\.]+)', clean_sql, flags=re.IGNORECASE):
        t_clean = t.strip().split(".")[-1].upper()
        if t_clean not in ("SELECT", "DUAL", "WHERE", "SET", "VALUES", "ON") and len(t_clean) > 1:
            tables.add(t_clean)

    cleaned = set()
    for t in tables:
        pure = t.split(".")[-1].replace("`", "").replace('"', "").replace("'", "")
        if pure.isidentifier() and pure not in ("SELECT", "WHERE", "SET", "VALUES", "DUAL"):
            cleaned.add(pure)
    return sorted(cleaned)


def _parse_sql_xml(content: str, rel: str) -> Dict[str, dict]:
    queries: Dict[str, dict] = {}
    if "<sqlMap" not in content and "<mapper" not in content:
        return queries
    try:
        from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    except ImportError:
        raise RuntimeError(t("SQL indexing needs beautifulsoup4: pip install -r requirements.txt"))
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
    ns_match = re.search(r'<(?:sqlMap|mapper)[^>]+namespace=["\']([^"\']+)["\']', content, re.IGNORECASE)
    namespace = ns_match.group(1) if ns_match else ""
    soup = BeautifulSoup(content, "html.parser")

    for q_type in _TAG_TYPES:
        for tag in soup.find_all(q_type):
            q_id = tag.get("id")
            if not q_id:
                continue
            full_key = f"{namespace}.{q_id}" if namespace else q_id
            sql_text = tag.text.strip()
            tables = extract_tables_from_sql(sql_text)
            m = re.search(rf'<{q_type}[^>]+id=["\']{re.escape(q_id)}["\']', content, re.IGNORECASE)
            line_no = content[: m.start()].count("\n") + 1 if m else 1
            queries[full_key] = {
                "namespace": namespace,
                "id": q_id,
                "query_type": q_type.upper(),
                "xml_file": rel,
                "line": line_no,
                "tables": tables,
                "sql_preview": sql_text[:120].replace("\n", " ").strip(),
            }
    return queries


def parse_sql_xml_files(repo_root: Path, cache_file: Path) -> Dict[str, dict]:
    xml_paths = [p for p in iter_repo_files(repo_root, (".xml",))
                 if not any(ign in p.relative_to(repo_root).as_posix().lower() for ign in _IGNORED_XML_NAMES)]
    xml_queries: Dict[str, dict] = {}
    for _, queries in parse_with_cache(cache_file, xml_paths,
                                       lambda p, text: _parse_sql_xml(text, p.relative_to(repo_root).as_posix())):
        xml_queries.update(queries)
    return xml_queries


def _parse_java_dao(content: str, rel: str) -> Dict[str, List[dict]]:
    dao_calls: Dict[str, List[dict]] = {}
    lines = content.splitlines()
    current_method = None
    current_method_line = 1
    for idx, line in enumerate(lines, 1):
        m_match = _METHOD_DECL_RE.search(line)
        if m_match and not any(kw in line for kw in ("if", "while", "for", "switch", "catch", "new")):
            current_method = m_match.group(1)
            current_method_line = idx
        call_match = _SQL_CALL_RE.search(line)
        if call_match:
            sql_id = call_match.group(1)
            dao_calls.setdefault(sql_id, []).append(
                {
                    "java_file": rel,
                    "method": current_method or "unknown",
                    "method_line": current_method_line,
                    "call_line": idx,
                }
            )
    return dao_calls


def parse_java_dao_files(repo_root: Path, cache_file: Path) -> Dict[str, List[dict]]:
    dao_paths = [p for p in iter_repo_files(repo_root, (".java",)) if "dao" in p.name.lower()]
    dao_calls: Dict[str, List[dict]] = {}
    for _, calls in parse_with_cache(cache_file, dao_paths,
                                     lambda p, text: _parse_java_dao(text, p.relative_to(repo_root).as_posix())):
        for sql_id, callers in calls.items():
            dao_calls.setdefault(sql_id, []).extend(callers)
    return dao_calls


def build_sql_mapping(repo_root: Path, out_file: Path) -> Dict[str, dict]:
    xml_queries = parse_sql_xml_files(repo_root, out_file.with_name("sql_xml_files.json"))
    dao_calls = parse_java_dao_files(repo_root, out_file.with_name("sql_dao_files.json"))
    integrated: Dict[str, dict] = {}

    for key in set(xml_queries.keys()) | set(dao_calls.keys()):
        xml_info = xml_queries.get(key, {})
        java_info = dao_calls.get(key, [])
        if not java_info and "." in key:
            java_info = dao_calls.get(key.split(".")[-1], [])
        integrated[key] = {
            "query_key": key,
            "xml_file": xml_info.get("xml_file", ""),
            "xml_line": xml_info.get("line", 0),
            "query_type": xml_info.get("query_type", "UNKNOWN"),
            "tables": xml_info.get("tables", []),
            "sql_preview": xml_info.get("sql_preview", ""),
            "dao_callers": java_info,
        }

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(integrated, indent=2, ensure_ascii=False), encoding="utf-8")
    return integrated
