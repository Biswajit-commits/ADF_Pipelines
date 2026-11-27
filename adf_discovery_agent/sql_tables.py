"""Extracts table references from SQL queries (Lookup activities only)."""
from __future__ import annotations

import re
from dataclasses import dataclass

try:  # optional dependency
    import sqlglot
    from sqlglot import exp
    HAS_SQLGLOT = True
except Exception:  # noqa: BLE001
    HAS_SQLGLOT = False


@dataclass(frozen=True)
class TableRef:
    """A table reference; database is empty when not given, schema defaults to dbo."""

    database: str
    schema: str
    table: str

    def key(self) -> tuple[str, str, str]:
        """Case-insensitive identity."""
        return (self.database.lower(), self.schema.lower(), self.table.lower())


_IDENT = r'(?:\[[^\]]+\]|"[^"]+"|[A-Za-z_#][\w$#]*)'
_NAME = rf"{_IDENT}(?:\s*\.\s*{_IDENT}){{0,2}}"
_FROM_JOIN = re.compile(rf"\b(?:FROM|JOIN)\s+(?!\()({_NAME})", re.IGNORECASE)
_CTE = re.compile(rf"(?:\bWITH|,)\s*({_IDENT})\s*(?:\([^()]*\))?\s+AS\s*\(", re.IGNORECASE)
_PART = re.compile(_IDENT)


def _strip(ident: str) -> str:
    ident = ident.strip()
    if (ident.startswith("[") and ident.endswith("]")) or (ident.startswith('"') and ident.endswith('"')):
        return ident[1:-1]
    return ident


def _clean_sql(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def _make(parts: list[str]) -> TableRef | None:
    parts = [_strip(p) for p in parts if p.strip()]
    if not parts or not parts[-1]:
        return None
    if len(parts) == 1:
        return TableRef("", "dbo", parts[0])
    if len(parts) == 2:
        return TableRef("", parts[0] or "dbo", parts[1])
    return TableRef(parts[-3], parts[-2] or "dbo", parts[-1])


def _dedupe(refs: list[TableRef]) -> list[TableRef]:
    seen: set[tuple[str, str, str]] = set()
    out = []
    for r in refs:
        if r.key() not in seen:
            seen.add(r.key())
            out.append(r)
    return out


def extract_tables_regex(sql: str) -> list[TableRef]:
    """Regex fallback: identifiers after FROM/JOIN, ignoring subqueries and CTE names."""
    clean = _clean_sql(sql)
    ctes = {_strip(m.group(1)).lower() for m in _CTE.finditer(clean)}
    refs = []
    for m in _FROM_JOIN.finditer(clean):
        ref = _make(_PART.findall(m.group(1)))
        if ref is None or ref.table.startswith("@"):
            continue
        if ref.database == "" and ref.schema == "dbo" and ref.table.lower() in ctes:
            continue
        refs.append(ref)
    return _dedupe(refs)


def extract_tables_sqlglot(sql: str) -> list[TableRef]:
    """sqlglot (T-SQL dialect) extraction, excluding CTE names."""
    refs = []
    for stmt in sqlglot.parse(sql, read="tsql"):
        if stmt is None:
            continue
        ctes = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
        for t in stmt.find_all(exp.Table):
            name = t.name
            if not name or (not t.db and name.lower() in ctes):
                continue
            refs.append(TableRef(t.catalog or "", t.db or "dbo", name))
    return _dedupe(refs)


def extract_tables(sql: str, use_sqlglot: bool | None = None) -> list[TableRef]:
    """Table references in a query; uses sqlglot when installed, otherwise the regex fallback."""
    if not sql or not sql.strip():
        return []
    if use_sqlglot is None:
        use_sqlglot = HAS_SQLGLOT
    if use_sqlglot and HAS_SQLGLOT:
        try:
            refs = extract_tables_sqlglot(sql)
            if refs:
                return refs
        except Exception:  # noqa: BLE001 - fall back on any parser error
            pass
    return extract_tables_regex(sql)
