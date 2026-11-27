"""Identifies config (control) tables from Lookup activities (Section 7.11.1 - 7.11.2)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .models import UNRESOLVED, Activity, Estate, LinkedService
from .sql_tables import TableRef, extract_tables
from .warnings_log import WarningsLog

ELIGIBLE_TYPES = {"SqlServer", "AzureSqlDatabase", "AzureSqlMI", "AzureSqlDW"}

CONFIG_TABLE_COLUMNS = ["config_table_id", "linked_service", "linked_service_type", "server", "database", "schema",
                        "table", "source_procedure", "access_methods", "roles", "lookup_activities", "pipelines",
                        "pipeline_count", "sample_query", "column_count", "row_count", "primary_key",
                        "sensitive_columns", "ddl_status", "source_ddl_file", "data_file"]

SENSITIVE = re.compile(r"password|pwd|secret|token|apikey|api_key|connectionstring|connection_string|"
                       r"accountkey|account_key|sas", re.IGNORECASE)

_SERVER_KEYS = {"data source", "server", "address", "addr", "network address"}
_DB_KEYS = {"initial catalog", "database"}


@dataclass
class ConfigTable:
    """One config table (one row of config_tables.csv) plus loaded metadata."""

    config_table_id: str
    linked_service: str
    linked_service_type: str
    server: str
    database: str
    schema: str
    table: str
    source_procedure: str = ""
    access_methods: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)
    lookup_activities: set[str] = field(default_factory=set)
    pipelines: set[str] = field(default_factory=set)
    sample_query: str = ""
    ddl_status: str = "PENDING_METADATA"
    columns: list[dict[str, Any]] = field(default_factory=list)
    row_count: int | None = None
    primary_key: list[str] = field(default_factory=list)
    source_ddl_file: str = ""
    data_file: str = ""

    @property
    def sensitive_columns(self) -> list[str]:
        """Column names that look like secrets (names only, never values)."""
        return [c["column_name"] for c in self.columns if is_sensitive(c["column_name"])]

    def row(self) -> dict[str, Any]:
        """Row for config_tables.csv."""
        loaded = self.ddl_status == "METADATA_LOADED"
        return {
            "config_table_id": self.config_table_id, "linked_service": self.linked_service,
            "linked_service_type": self.linked_service_type, "server": self.server, "database": self.database,
            "schema": self.schema, "table": self.table, "source_procedure": self.source_procedure,
            "access_methods": sorted(self.access_methods), "roles": sorted(self.roles),
            "lookup_activities": sorted(self.lookup_activities), "pipelines": sorted(self.pipelines),
            "pipeline_count": len(self.pipelines), "sample_query": self.sample_query,
            "column_count": len(self.columns) if loaded else None,
            "row_count": self.row_count if loaded else None,
            "primary_key": self.primary_key if loaded else [],
            "sensitive_columns": self.sensitive_columns, "ddl_status": self.ddl_status,
            "source_ddl_file": self.source_ddl_file, "data_file": self.data_file,
        }


def is_sensitive(column_name: str) -> bool:
    """True when the column name suggests a secret."""
    return bool(SENSITIVE.search(column_name or ""))


def _is_expression(v: Any) -> bool:
    if isinstance(v, dict):
        return True
    return isinstance(v, str) and (v.lstrip().startswith("@") or "@{" in v)


def _plain(v: Any) -> str:
    return "" if v is None or _is_expression(v) else str(v).strip()


def _parse_connection_string(cs: str) -> tuple[str, str]:
    server = database = ""
    for part in cs.split(";"):
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        k, v = k.strip().lower(), v.strip().strip("'\"")
        if k in _SERVER_KEYS and not server:
            server = re.sub(r"^tcp:", "", v, flags=re.IGNORECASE).split(",")[0].strip()
        elif k in _DB_KEYS and not database:
            database = v
    return server, database


def source_location(ls: LinkedService | None) -> tuple[str, str]:
    """(server, database) for a linked service; UNRESOLVED when not determinable. Never returns secrets."""
    if ls is None:
        return UNRESOLVED, UNRESOLVED
    tp = ls.type_properties
    if "server" in tp or "database" in tp:
        return _plain(tp.get("server")) or UNRESOLVED, _plain(tp.get("database")) or UNRESOLVED
    cs = tp.get("connectionString")
    if isinstance(cs, dict) and cs.get("type") == "SecureString" and isinstance(cs.get("value"), str):
        cs = cs["value"]
    if not isinstance(cs, str) or _is_expression(cs):
        return UNRESOLVED, UNRESOLVED
    server, database = _parse_connection_string(cs)
    return server or UNRESOLVED, database or UNRESOLVED


def _collapse(q: str) -> str:
    return re.sub(r"\s+", " ", q).strip()[:1000]


def _lists(acts: list[Activity]):
    yield acts
    for a in acts:
        for _, inner in a.inner:
            yield from _lists(inner)


def _role(lookup: Activity, siblings: list[Activity]) -> str:
    pat = re.compile(r"activity\(\s*'" + re.escape(lookup.name) + r"'\s*\)\s*\.\s*output\s*\.\s*value",
                     re.IGNORECASE)
    for s in siblings:
        if s.type == "ForEach":
            items = s.type_properties.get("items")
            value = items.get("value") if isinstance(items, dict) else items
            if isinstance(value, str) and pat.search(value):
                return "loop_driver"
    first = lookup.type_properties.get("firstRowOnly", True)
    if first is True or (isinstance(first, str) and first.lower() == "true"):
        return "single_value"
    return "other"


def identify_config_tables(estate: Estate, warnings: WarningsLog,
                           use_sqlglot: bool | None = None) -> dict[str, ConfigTable]:
    """Find config tables read by Lookup activities at any depth, merged by config_table_id."""
    tables: dict[str, ConfigTable] = {}
    for pname in sorted(estate.pipelines):
        pl = estate.pipelines[pname]
        for acts in _lists(pl.activities):
            for act in acts:
                if act.type != "Lookup":
                    continue
                _process_lookup(estate, act, acts, tables, warnings, use_sqlglot)
    return dict(sorted(tables.items()))


def _process_lookup(estate: Estate, act: Activity, siblings: list[Activity], tables: dict[str, ConfigTable],
                    warnings: WarningsLog, use_sqlglot: bool | None) -> None:
    tp = act.type_properties
    src = tp.get("source") if isinstance(tp.get("source"), dict) else {}
    ds = estate.datasets.get(act.dataset) if act.dataset and act.dataset != UNRESOLVED else None
    ls_name = ds.linked_service if ds and ds.linked_service else UNRESOLVED
    ls = estate.linked_services.get(ls_name)
    ls_type = ls.type if ls else ""
    server, database = source_location(ls)
    role = _role(act, siblings)
    query = src.get("sqlReaderQuery", src.get("query"))
    proc = src.get("sqlReaderStoredProcedureName")
    refs: list[TableRef] = []
    sample = ""
    procedure = ""
    if query is not None:
        if _is_expression(query):
            method = "expression"
        else:
            method, sample = "query", _collapse(str(query))
            refs = extract_tables(str(query), use_sqlglot)
    elif proc is not None:
        method = "expression" if _is_expression(proc) else "stored_procedure"
        procedure = _plain(proc)
    else:
        dtp = ds.type_properties if ds else {}
        schema, table = dtp.get("schema"), dtp.get("table")
        legacy = dtp.get("tableName")
        if _is_expression(schema) or _is_expression(table) or (table is None and _is_expression(legacy)):
            method = "expression"
        else:
            method = "table"
            if table:
                refs = [TableRef("", _plain(schema) or "dbo", _plain(table).strip("[]\""))]
            elif legacy:
                parts = [p.strip().strip("[]\"") for p in str(legacy).split(".")]
                refs = [TableRef("", parts[-2] if len(parts) > 1 else "dbo", parts[-1])]
    entry = f"{act.pipeline_name}.{act.name}"
    if method == "stored_procedure":
        cid = f"{ls_name}|proc|{procedure}".lower()
        targets = [(cid, TableRef("", UNRESOLVED, UNRESOLVED))]
    elif refs:
        targets = [(f"{ls_name}|{r.schema}|{r.table}".lower(), r) for r in refs]
    else:
        warnings.add("activity", act.name, "Could not determine the config table read by this Lookup "
                     f"(access method: {method})", act.pipeline_name)
        targets = [(f"{ls_name}|{UNRESOLVED}|{UNRESOLVED}".lower(), TableRef("", UNRESOLVED, UNRESOLVED))]
    for cid, ref in targets:
        ct = tables.get(cid)
        if ct is None:
            db = ref.database or database
            ct = ConfigTable(cid, ls_name, ls_type, server, db, ref.schema, ref.table, source_procedure=procedure)
            if method == "stored_procedure":
                ct.ddl_status = "PROC_SOURCE"
            elif ls_type not in ELIGIBLE_TYPES:
                ct.ddl_status = "UNSUPPORTED_SOURCE_TYPE"
            elif UNRESOLVED in (server, db, ref.schema, ref.table):
                ct.ddl_status = "UNRESOLVED"
            tables[cid] = ct
        ct.access_methods.add(method)
        ct.roles.add(role)
        ct.lookup_activities.add(entry)
        ct.pipelines.add(act.pipeline_name)
        if sample and not ct.sample_query:
            ct.sample_query = sample


def column_rows(tables: dict[str, ConfigTable]) -> list[dict[str, Any]]:
    """Rows for config_table_columns.csv (tables with loaded metadata only)."""
    rows = []
    for ct in tables.values():
        if ct.ddl_status != "METADATA_LOADED":
            continue
        pk = {c.lower(): i for i, c in enumerate(ct.primary_key, start=1)}
        for c in ct.columns:
            ident = c["is_identity"]
            rows.append({
                "config_table_id": ct.config_table_id, "schema": ct.schema, "table": ct.table,
                "column_name": c["column_name"], "ordinal_position": c["ordinal_position"],
                "data_type": c["data_type"], "max_length": c["max_length"],
                "numeric_precision": c["numeric_precision"], "numeric_scale": c["numeric_scale"],
                "datetime_precision": c["datetime_precision"], "is_nullable": c["is_nullable"],
                "default_value": c["default_value"], "is_identity": ident,
                "identity_seed": c["identity_seed"] if ident else None,
                "identity_increment": c["identity_increment"] if ident else None,
                "is_primary_key": c["column_name"].lower() in pk,
                "primary_key_ordinal": pk.get(c["column_name"].lower()),
                "is_sensitive": is_sensitive(c["column_name"]),
            })
    return rows


CONFIG_COLUMN_COLUMNS = ["config_table_id", "schema", "table", "column_name", "ordinal_position", "data_type",
                         "max_length", "numeric_precision", "numeric_scale", "datetime_precision", "is_nullable",
                         "default_value", "is_identity", "identity_seed", "identity_increment", "is_primary_key",
                         "primary_key_ordinal", "is_sensitive"]
