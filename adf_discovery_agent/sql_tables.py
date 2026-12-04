"""Extracts table references from Lookup SQL queries (sqlglot when installed, regex fallback otherwise).

sql_tables.py finds the tables a SQL query reads from. 

config_tables.py uses it to work out which config tables a Lookup activity's sqlReaderQuery reads.

"""

from __future__ import annotations

import re
from typing import Optional

try:  # optional dependency
    import sqlglot
    from sqlglot import exp
    HAVE_SQLGLOT = True
except ImportError:  # pragma: no cover - depends on environment
    sqlglot = None
    exp = None
    HAVE_SQLGLOT = False

_IDENT = r'(?:\[[^\]]+\]|"[^"]+"|[A-Za-z_#][\w$#]*)'
_NAME = rf"{_IDENT}(?:\s*\.\s*{_IDENT}){{0,2}}"
_FROM_JOIN = re.compile(rf"\b(?:FROM|JOIN)\s+({_NAME})(\s*\()?", re.IGNORECASE)
_CTE = re.compile(rf"(?:\bWITH|,)\s*({_IDENT})\s*(?:\([^()]*\))?\s+AS\s*\(", re.IGNORECASE)
_PART = re.compile(_IDENT)

TableRef = tuple[str, str, str]  # (database, schema, table)


def _strip(part: str) -> str:
    """Remove brackets or double quotes around an identifier."""
    if len(part) >= 2 and ((part[0] == "[" and part[-1] == "]") or (part[0] == '"' and part[-1] == '"')):
        return part[1:-1]
    return part


def _clean_sql(sql: str) -> str:
    """Remove comments and string literals so they cannot produce false matches."""
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def _regex_tables(sql: str) -> list[TableRef]:
    """Regex-based extraction of FROM/JOIN table references, excluding CTE names and subqueries."""
    sql = _clean_sql(sql)
    ctes = {_strip(m.group(1)).lower() for m in _CTE.finditer(sql)}
    out = []
    for m in _FROM_JOIN.finditer(sql):
        if m.group(2):  # function call such as OPENJSON(...)
            continue
        parts = [_strip(p) for p in _PART.findall(m.group(1))]
        if len(parts) == 1 and parts[0].lower() in ctes:
            continue
        if parts[0].startswith("@"):
            continue
        db = parts[-3] if len(parts) == 3 else ""
        schema = parts[-2] if len(parts) >= 2 else ""
        out.append((db, schema, parts[-1]))
    return out


def _sqlglot_tables(sql: str) -> list[TableRef]:
    """sqlglot-based extraction (T-SQL dialect)."""
    out = []
    for stmt in sqlglot.parse(sql, read="tsql"):
        if stmt is None:
            continue
        ctes = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
        for t in stmt.find_all(exp.Table):
            if not t.name or (not t.db and t.name.lower() in ctes):
                continue
            out.append((t.catalog or "", t.db or "", t.name))
    return out


def extract_tables(sql: str, use_sqlglot: Optional[bool] = None) -> list[TableRef]:
    """Return distinct (database, schema, table) references; schema defaults to dbo.

    use_sqlglot: None = use sqlglot if installed; False = force the regex fallback.
    """
    if use_sqlglot is None:
        use_sqlglot = HAVE_SQLGLOT
    refs: list[TableRef] = []
    if use_sqlglot and HAVE_SQLGLOT:
        try:
            refs = _sqlglot_tables(sql)
        except Exception:
            refs = _regex_tables(sql)
    else:
        refs = _regex_tables(sql)
    seen, result = set(), []
    for db, schema, table in refs:
        schema = schema or "dbo"
        key = (db.lower(), schema.lower(), table.lower())
        if key not in seen:
            seen.add(key)
            result.append((db, schema, table))
    return result
