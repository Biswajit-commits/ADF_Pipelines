"""Identifies config (control) tables read by Lookup activities (Section 7.11.1 and 7.11.2).

config_tables.py finds the config tables that your Azure Data Factory (ADF) pipelines read through their Lookup activities. 

Config tables are the control tables that drive pipeline behaviour, and the file builds one deduplicated inventory row per table.

In short, this file is the "which control tables do the pipelines depend on" step of the discovery agent.
"""

from __future__ import annotations

import re
from typing import Any

from .loader import iter_activity_lists, ref_name
from .models import UNRESOLVED, Activity, Repo
from .sql_tables import extract_tables
from .warnings_log import WarningsLog

ELIGIBLE_TYPES = {"SqlServer", "AzureSqlDatabase", "AzureSqlMI", "AzureSqlDW"}
_SERVER_KEYS = {"data source", "server", "address", "addr", "network address"}
_DB_KEYS = {"initial catalog", "database"}


def is_expression(value: Any) -> bool:
    """True for ADF expression objects or strings that use @ expressions."""
    if isinstance(value, dict):
        return True
    return isinstance(value, str) and (value.lstrip().startswith("@") or "@{" in value)


def server_and_database(ls_type_properties: dict[str, Any]) -> tuple[str, str]:
    """Return (server, database) from linked service properties. Never returns credentials."""
    server = ls_type_properties.get("server")
    database = ls_type_properties.get("database")
    if server is not None or database is not None:
        return _clean_value(server, server=True), _clean_value(database)
    cs = ls_type_properties.get("connectionString")
    if isinstance(cs, dict) and cs.get("type") == "SecureString":
        cs = cs.get("value")
    if not isinstance(cs, str) or is_expression(cs):
        return UNRESOLVED, UNRESOLVED
    srv = db = None
    for part in cs.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip().lower()
        if k in _SERVER_KEYS:
            srv = v.strip()
        elif k in _DB_KEYS:
            db = v.strip()
    return _clean_value(srv, server=True), _clean_value(db)


def _clean_value(value: Any, server: bool = False) -> str:
    """Normalise a server/database value; expressions and missing values become UNRESOLVED."""
    if not isinstance(value, str) or not value.strip() or is_expression(value):
        return UNRESOLVED
    value = value.strip()
    if server:
        value = re.sub(r"^tcp:", "", value, flags=re.IGNORECASE).split(",")[0].strip()
    return value


def _split_table_name(name: str) -> tuple[str, str]:
    """Split a legacy tableName such as [dbo].[t] or dbo.t into (schema, table)."""
    parts = [p.strip("[]\"") for p in re.findall(r'\[[^\]]+\]|"[^"]+"|[^.]+', name)]
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    return "dbo", parts[0] if parts else name


def _loop_driver(lookup: Activity, siblings: list[Activity]) -> bool:
    """True if a ForEach in the same list iterates over this Lookup's output.value."""
    pat = re.compile(r"activity\(\s*'" + re.escape(lookup.name) + r"'\s*\)\s*\.output\.value", re.IGNORECASE)
    for a in siblings:
        if a.type == "ForEach":
            items = a.type_properties.get("items")
            val = items.get("value") if isinstance(items, dict) else items
            if isinstance(val, str) and pat.search(val):
                return True
    return False


def identify_config_tables(repo: Repo, warnings: WarningsLog) -> list[dict[str, Any]]:
    """Return one merged row per config table referenced by Lookup activities."""
    rows: dict[str, dict[str, Any]] = {}
    for pl in sorted(repo.pipelines.values(), key=lambda p: p.name):
        for siblings in iter_activity_lists(pl.activities):
            for act in siblings:
                if act.type != "Lookup":
                    continue
                try:
                    for ref in _lookup_refs(act, siblings, repo, warnings):
                        _merge(rows, ref, act)
                except Exception as exc:
                    warnings.add("activity", act.name, f"Could not analyse Lookup: {exc}", pl.name)
    result = [rows[k] for k in sorted(rows)]
    finalize_rows(result)
    return result


def _lookup_refs(act: Activity, siblings: list[Activity], repo: Repo,
                 warnings: WarningsLog) -> list[dict[str, Any]]:
    """Analyse one Lookup and return one partial row per table it reads."""
    tp = act.type_properties
    src = tp.get("source") if isinstance(tp.get("source"), dict) else {}
    ds_name = ref_name(tp.get("dataset"), warnings, "activity", act.name, act.pipeline_name, "dataset reference")
    ds = repo.datasets.get(ds_name or "")
    ls_name = ds.linked_service if ds and ds.linked_service else UNRESOLVED
    ls = repo.linked_services.get(ls_name)
    ls_type = ls.type if ls else ""
    server, database = server_and_database(ls.type_properties) if ls else (UNRESOLVED, UNRESOLVED)
    if _loop_driver(act, siblings):
        role = "loop_driver"
    elif tp.get("firstRowOnly", True) in (True, "true", "True"):
        role = "single_value"
    else:
        role = "other"
    query = src.get("sqlReaderQuery", src.get("query"))
    proc = src.get("sqlReaderStoredProcedureName")
    base = {"linked_service": ls_name, "linked_service_type": ls_type, "server": server, "database": database,
            "role": role, "query": "", "procedure": ""}
    tables: list[tuple[str, str]] = []
    if query is not None:
        if is_expression(query):
            method = "expression"
        else:
            method = "query"
            base["query"] = query
            tables = [(s, t) for _, s, t in extract_tables(query)]
    elif proc is not None:
        if is_expression(proc):
            method = "expression"
        else:
            method = "stored_procedure"
            base["procedure"] = proc
    else:
        dtp = ds.type_properties if ds else {}
        schema, table = dtp.get("schema"), dtp.get("table")
        legacy = dtp.get("tableName")
        if is_expression(schema) or is_expression(table) or (table is None and is_expression(legacy)):
            method = "expression"
        else:
            method = "table"
            if isinstance(table, str) and table:
                tables = [(schema if isinstance(schema, str) and schema else "dbo", table)]
            elif isinstance(legacy, str) and legacy:
                tables = [_split_table_name(legacy)]
    base["method"] = method
    if method == "stored_procedure":
        return [dict(base, schema=UNRESOLVED, table=UNRESOLVED)]
    if not tables:
        if ls_type in ELIGIBLE_TYPES or method != "table":
            warnings.add("activity", act.name, f"Could not determine config table read by Lookup ({method})",
                         act.pipeline_name)
        return [dict(base, schema=UNRESOLVED, table=UNRESOLVED)]
    return [dict(base, schema=s, table=t) for s, t in tables]


def _merge(rows: dict[str, dict[str, Any]], ref: dict[str, Any], act: Activity) -> None:
    """Merge a partial row into the deduplicated rows by config_table_id."""
    key_table = ref["table"]
    if ref["procedure"]:
        # Procedure lookups keep table UNRESOLVED; the procedure name keeps distinct procedures apart.
        key_table = f"{UNRESOLVED}:{ref['procedure']}"
    cid = f"{ref['linked_service']}|{ref['schema']}|{key_table}".lower()
    row = rows.get(cid)
    if row is None:
        row = rows[cid] = {
            "config_table_id": cid, "linked_service": ref["linked_service"],
            "linked_service_type": ref["linked_service_type"], "server": ref["server"], "database": ref["database"],
            "schema": ref["schema"], "table": ref["table"], "source_procedure": set(), "access_methods": set(),
            "roles": set(), "lookup_activities": set(), "pipelines": set(), "pipeline_count": 0, "sample_query": "",
            "column_count": "", "row_count": "", "primary_key": [], "sensitive_columns": [], "ddl_status": "",
            "source_ddl_file": "", "data_file": ""}
    if ref["procedure"]:
        row["source_procedure"].add(ref["procedure"])
    row["access_methods"].add(ref["method"])
    row["roles"].add(ref["role"])
    row["lookup_activities"].add(f"{act.pipeline_name}.{act.name}")
    row["pipelines"].add(act.pipeline_name)
    row["pipeline_count"] = len(row["pipelines"])
    if ref["query"] and not row["sample_query"]:
        row["sample_query"] = " ".join(ref["query"].split())[:1000]
    row["ddl_status"] = initial_status(row)


def initial_status(row: dict[str, Any]) -> str:
    """ddl_status before any metadata is loaded."""
    if row["source_procedure"]:
        return "PROC_SOURCE"
    if row["linked_service_type"] not in ELIGIBLE_TYPES:
        return "UNSUPPORTED_SOURCE_TYPE"
    if UNRESOLVED in (row["schema"], row["table"], row["server"], row["database"]):
        return "UNRESOLVED"
    return "PENDING_METADATA"


def finalize_rows(rows: list[dict[str, Any]]) -> None:
    """Convert merge sets into sorted lists for writing."""
    for r in rows:
        for k in ("source_procedure", "access_methods", "roles", "lookup_activities", "pipelines"):
            if isinstance(r[k], set):
                r[k] = sorted(r[k])


def table_key(server: str, database: str, schema: str, table: str) -> tuple[str, str, str, str]:
    """Case-insensitive match key for metadata."""
    return server.lower(), database.lower(), schema.lower(), table.lower()

