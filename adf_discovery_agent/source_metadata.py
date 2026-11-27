"""Metadata request scripts, loading returned metadata, live mode and reconstructed source DDL (7.11.3 - 7.11.7)."""
from __future__ import annotations

import csv
import logging
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config_tables import ConfigTable, is_sensitive
from .warnings_log import WarningsLog

log = logging.getLogger("adf_discovery_agent")

SUFFIXES = {"columns": "__columns.csv", "primary_keys": "__primary_keys.csv", "row_counts": "__row_counts.csv"}

_WANTED = """WITH wanted (table_schema, table_name) AS (
    SELECT s, t FROM (VALUES {values}) AS v (s, t)
)"""

COLUMNS_SQL = _WANTED + """
SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.ORDINAL_POSITION, c.DATA_TYPE,
       c.CHARACTER_MAXIMUM_LENGTH, c.NUMERIC_PRECISION, c.NUMERIC_SCALE, c.DATETIME_PRECISION,
       c.IS_NULLABLE, c.COLUMN_DEFAULT,
       COLUMNPROPERTY(OBJECT_ID(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)), c.COLUMN_NAME, 'IsIdentity') AS IS_IDENTITY,
       IDENT_SEED(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)) AS IDENT_SEED,
       IDENT_INCR(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)) AS IDENT_INCR
FROM INFORMATION_SCHEMA.COLUMNS AS c
JOIN wanted AS w ON c.TABLE_SCHEMA = w.table_schema AND c.TABLE_NAME = w.table_name
ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION;"""

PRIMARY_KEYS_SQL = _WANTED + """
SELECT kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.COLUMN_NAME, kcu.ORDINAL_POSITION
FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS AS tc
JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE AS kcu
  ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA AND tc.TABLE_NAME = kcu.TABLE_NAME
JOIN wanted AS w ON kcu.TABLE_SCHEMA = w.table_schema AND kcu.TABLE_NAME = w.table_name
WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
ORDER BY kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.ORDINAL_POSITION;"""

ROW_COUNTS_SQL = _WANTED + """
SELECT s.name AS TABLE_SCHEMA, t.name AS TABLE_NAME, SUM(p.rows) AS ROW_COUNT
FROM sys.tables AS t
JOIN sys.schemas AS s ON t.schema_id = s.schema_id
JOIN sys.partitions AS p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
JOIN wanted AS w ON s.name = w.table_schema AND t.name = w.table_name
GROUP BY s.name, t.name;"""


def safe_name(value: str) -> str:
    """Replace any character outside [A-Za-z0-9_.-] with '_' (for file names)."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value or "")


def prefix(server: str, database: str) -> str:
    """File name prefix <server>__<database>."""
    return f"{safe_name(server)}__{safe_name(database)}"


def _sq(value: str) -> str:
    return value.replace("'", "''")


def _values(tables: list[ConfigTable]) -> str:
    return ", ".join(f"('{_sq(t.schema)}', '{_sq(t.table)}')" for t in tables)


def _bq(ident: str) -> str:
    return "[" + ident.replace("]", "]]") + "]"


def queries_for(tables: list[ConfigTable]) -> dict[str, str]:
    """The three metadata queries restricted to the given tables."""
    v = _values(tables)
    return {"columns": COLUMNS_SQL.format(values=v), "primary_keys": PRIMARY_KEYS_SQL.format(values=v),
            "row_counts": ROW_COUNTS_SQL.format(values=v)}


def data_queries_for(tables: list[ConfigTable]) -> list[tuple[str, str]]:
    """(output file name, SELECT *) per table."""
    return [(f"{safe_name(t.database)}.{safe_name(t.schema)}.{safe_name(t.table)}.csv",
             f"SELECT * FROM {_bq(t.schema)}.{_bq(t.table)};") for t in tables]


def group_pending(tables: dict[str, ConfigTable]) -> dict[tuple[str, str], list[ConfigTable]]:
    """Pending tables grouped by (server, database), sorted."""
    groups: dict[tuple[str, str], list[ConfigTable]] = defaultdict(list)
    for t in tables.values():
        if t.ddl_status == "PENDING_METADATA":
            groups[(t.server, t.database)].append(t)
    return {k: sorted(v, key=lambda t: (t.schema.lower(), t.table.lower())) for k, v in sorted(groups.items())}


def write_request(output: Path, tables: dict[str, ConfigTable]) -> Path | None:
    """Write source_metadata_request/ for databases still pending metadata; None when nothing is pending."""
    groups = group_pending(tables)
    folder = output / "source_metadata_request"
    if not groups:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    readme = [
        "# Config table metadata request", "",
        "The ADF Discovery Agent found configuration (control) tables that ADF pipelines read at runtime.",
        "To recreate them in Snowflake we need their structure. Please run the scripts below with a",
        "**read-only** login. The scripts contain SELECT statements only.", "",
        "## Output format", "",
        "- Save each result as a CSV file: UTF-8, comma separated, one header row, double-quote quoting.",
        "- Use the exact output file names given in the comment above each query.",
        "- Return all files together in one folder.",
        "- The data scripts (`*__data.sql`) are **optional**. Run them only if data export is approved.", "",
        "These queries target SQL Server and Azure SQL. For Azure Synapse dedicated SQL pools the row count",
        "query may need adjusting by the DBA.", "",
        "## Scripts to run", "",
    ]
    for (server, database), group in groups.items():
        p = prefix(server, database)
        qs = queries_for(group)
        lines = [f"-- Metadata request for server {server}, database {database}",
                 f"-- Run against database: {database}", ""]
        for kind in ("columns", "primary_keys", "row_counts"):
            lines += [f"-- Output file: {p}{SUFFIXES[kind]}", qs[kind], ""]
        (folder / f"{p}__metadata.sql").write_text("\n".join(lines), encoding="utf-8-sig")
        data_lines = [f"-- OPTIONAL data export for server {server}, database {database}", ""]
        for fname, q in data_queries_for(group):
            data_lines += [f"-- Output file: {fname}", q, ""]
        (folder / f"{p}__data.sql").write_text("\n".join(data_lines), encoding="utf-8-sig")
        readme += [f"### Server `{server}`, database `{database}`", "",
                   f"- Run `{p}__metadata.sql`; save `{p}__columns.csv`, `{p}__primary_keys.csv`, "
                   f"`{p}__row_counts.csv`.",
                   f"- Optional: run `{p}__data.sql`; save one file per table as named in the script.",
                   f"- Tables: {', '.join(f'{t.schema}.{t.table}' for t in group)}", ""]
    (folder / "README.md").write_text("\n".join(readme), encoding="utf-8-sig")
    return folder


def _get(row: dict[str, str], key: str) -> str:
    for k, v in row.items():
        if k and k.strip().lower() == key.lower():
            return (v or "").strip()
    return ""


def _int(v: str) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_metadata(folder: Path, tables: dict[str, ConfigTable], warnings: WarningsLog) -> None:
    """Load returned metadata CSVs and data files into the config tables (Section 7.11.4)."""
    folder = Path(folder)
    if not folder.is_dir():
        warnings.add("file", str(folder), "Source metadata folder not found")
        return
    files = {p.name.lower(): p for p in folder.iterdir() if p.is_file()}
    by_db: dict[tuple[str, str], list[ConfigTable]] = defaultdict(list)
    for t in tables.values():
        if t.ddl_status in ("PENDING_METADATA", "METADATA_LOADED", "TABLE_NOT_FOUND_IN_METADATA"):
            by_db[(t.server, t.database)].append(t)
    for (server, database), group in by_db.items():
        p = prefix(server, database).lower()
        present = {k: files.get(p + s) for k, s in SUFFIXES.items()}
        if not any(present.values()):
            continue
        data: dict[str, list[dict[str, str]]] = {}
        for kind, path in present.items():
            try:
                data[kind] = _read_csv(path) if path else []
            except Exception as exc:  # noqa: BLE001
                warnings.add("file", path.name if path else kind, f"Could not read metadata file: {exc}")
                data[kind] = []
        for t in group:
            key = (t.schema.lower(), t.table.lower())

            def mine(rows: list[dict[str, str]]) -> list[dict[str, str]]:
                return [r for r in rows if (_get(r, "TABLE_SCHEMA").lower(), _get(r, "TABLE_NAME").lower()) == key]

            cols = mine(data["columns"])
            if not cols:
                t.ddl_status = "TABLE_NOT_FOUND_IN_METADATA"
                t.columns, t.primary_key, t.row_count = [], [], None
                warnings.add("file", f"{t.schema}.{t.table}",
                             f"Config table not found in metadata provided for {server}/{database}")
                continue
            t.columns = []
            for r in sorted(cols, key=lambda r: _int(_get(r, "ORDINAL_POSITION")) or 0):
                length = _get(r, "CHARACTER_MAXIMUM_LENGTH")
                t.columns.append({
                    "column_name": _get(r, "COLUMN_NAME"),
                    "ordinal_position": _int(_get(r, "ORDINAL_POSITION")),
                    "data_type": _get(r, "DATA_TYPE"),
                    "max_length": "MAX" if length == "-1" else _int(length),
                    "numeric_precision": _int(_get(r, "NUMERIC_PRECISION")),
                    "numeric_scale": _int(_get(r, "NUMERIC_SCALE")),
                    "datetime_precision": _int(_get(r, "DATETIME_PRECISION")),
                    "is_nullable": _get(r, "IS_NULLABLE").upper() in ("YES", "1", "TRUE"),
                    "default_value": _get(r, "COLUMN_DEFAULT"),
                    "is_identity": _get(r, "IS_IDENTITY") in ("1", "true", "True", "TRUE"),
                    "identity_seed": _int(_get(r, "IDENT_SEED")),
                    "identity_increment": _int(_get(r, "IDENT_INCR")),
                })
            pks = sorted(mine(data["primary_keys"]), key=lambda r: _int(_get(r, "ORDINAL_POSITION")) or 0)
            t.primary_key = [_get(r, "COLUMN_NAME") for r in pks]
            rc = mine(data["row_counts"])
            t.row_count = _int(_get(rc[0], "ROW_COUNT")) if rc else None
            t.ddl_status = "METADATA_LOADED"
            for c in t.columns:
                if is_sensitive(c["column_name"]):
                    warnings.add("file", f"{t.schema}.{t.table}",
                                 f"Column '{c['column_name']}' looks sensitive; values must not be migrated "
                                 "without review")
            _attach_data_file(files, t, warnings)


def _attach_data_file(files: dict[str, Path], t: ConfigTable, warnings: WarningsLog) -> None:
    name = f"{safe_name(t.database)}.{safe_name(t.schema)}.{safe_name(t.table)}.csv".lower()
    path = files.get(name)
    if not path:
        return
    t.data_file = path.name
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            n = max(sum(1 for _ in csv.reader(f)) - 1, 0)
    except Exception as exc:  # noqa: BLE001
        warnings.add("file", path.name, f"Could not read data file: {exc}")
        return
    if t.row_count is not None:
        base = max(t.row_count, 1)
        if abs(n - t.row_count) > 0.1 * base:
            warnings.add("file", path.name,
                         f"Data file has {n} rows but metadata row count is {t.row_count} (differs by more than 10%)")


# ---------------------------------------------------------------- source DDL
_LEN_TYPES = {"char", "varchar", "nchar", "nvarchar", "binary", "varbinary"}
_PREC_SCALE = {"decimal", "numeric"}
_DT_PREC = {"datetime2", "time", "datetimeoffset"}


def column_type(c: dict[str, Any]) -> str:
    """T-SQL type with length / precision / scale."""
    t = c["data_type"]
    lt = t.lower()
    if lt in _LEN_TYPES and c["max_length"] is not None:
        return f"{t}({c['max_length']})"
    if lt in _PREC_SCALE and c["numeric_precision"] is not None:
        return f"{t}({c['numeric_precision']}, {c['numeric_scale'] or 0})"
    if lt in _DT_PREC and c["datetime_precision"] is not None:
        return f"{t}({c['datetime_precision']})"
    return t


def build_ddl(t: ConfigTable) -> str:
    """Reconstructed T-SQL CREATE TABLE (for reference only)."""
    lines = []
    for c in t.columns:
        parts = [_bq(c["column_name"]), column_type(c)]
        if c["is_identity"]:
            parts.append(f"IDENTITY({c['identity_seed'] if c['identity_seed'] is not None else 1}, "
                         f"{c['identity_increment'] if c['identity_increment'] is not None else 1})")
        parts.append("NULL" if c["is_nullable"] else "NOT NULL")
        if c["default_value"]:
            parts.append(f"DEFAULT {c['default_value']}")
        lines.append("    " + " ".join(parts))
    if t.primary_key:
        name = _bq(f"PK_{t.table}")
        lines.append(f"    CONSTRAINT {name} PRIMARY KEY ({', '.join(_bq(k) for k in t.primary_key)})")
    return ("-- RECONSTRUCTED FROM SOURCE METADATA BY ADF Discovery Agent. FOR REFERENCE ONLY.\n"
            f"-- Source: server {t.server}, database {t.database}\n"
            f"CREATE TABLE {_bq(t.schema)}.{_bq(t.table)} (\n" + ",\n".join(lines) + "\n);\n")


def write_source_ddl(output: Path, tables: dict[str, ConfigTable]) -> None:
    """Write source_ddl/<server>__<database>/<schema>.<table>.sql for every loaded table."""
    for t in tables.values():
        if t.ddl_status != "METADATA_LOADED":
            continue
        folder = output / "source_ddl" / prefix(t.server, t.database)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{safe_name(t.schema)}.{safe_name(t.table)}.sql"
        path.write_text(build_ddl(t), encoding="utf-8-sig")
        t.source_ddl_file = str(path.relative_to(output)).replace("\\", "/")


# ---------------------------------------------------------------- live mode
def parse_connections_yaml(path: Path) -> list[dict[str, str]]:
    """Read connections.yaml (PyYAML when installed, otherwise a minimal parser for the documented shape)."""
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text) or {}
        return [dict(c) for c in data.get("connections", [])]
    except ImportError:
        pass
    conns: list[dict[str, str]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip() or line.strip() == "connections:":
            continue
        s = line.strip()
        if s.startswith("- "):
            conns.append({})
            s = s[2:]
        if ":" in s and conns:
            k, _, v = s.partition(":")
            conns[-1][k.strip()] = v.strip().strip("'\"")
    return conns


def _connect(conn: dict[str, str]):
    try:
        import pyodbc  # type: ignore
    except ImportError as exc:
        raise SystemExit("Live metadata mode requires pyodbc and an installed ODBC driver "
                         "(pip install pyodbc).") from exc
    auth = conn.get("authentication", "ActiveDirectoryInteractive")
    parts = [f"DRIVER={{{conn.get('driver', 'ODBC Driver 18 for SQL Server')}}}",
             f"SERVER={conn['server']}", f"DATABASE={conn['database']}", "Encrypt=yes",
             "ApplicationIntent=ReadOnly"]
    if auth == "SqlPassword":
        user = os.environ.get(conn.get("username_env", ""), "")
        pwd = os.environ.get(conn.get("password_env", ""), "")
        if not user or not pwd:
            raise SystemExit(f"Credentials for {conn['server']}/{conn['database']} not found in the "
                             "environment variables named in connections.yaml.")
        parts += [f"UID={user}", f"PWD={pwd}"]
    else:
        parts.append(f"Authentication={auth}")
    cnx = pyodbc.connect(";".join(parts), timeout=60, readonly=True)
    cnx.timeout = 60
    return cnx


def _write_cursor_csv(cursor, path: Path) -> None:
    cols = [d[0] for d in cursor.description]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        w.writerow(cols)
        for row in cursor.fetchall():
            w.writerow(["" if v is None else v for v in row])


def run_live(connections_file: Path, output: Path, tables: dict[str, ConfigTable], warnings: WarningsLog,
             export_data: bool = False, connect=_connect) -> Path:
    """Run the metadata (and optionally data) SELECTs live and write CSVs into <output>/source_metadata/."""
    folder = output / "source_metadata"
    folder.mkdir(parents=True, exist_ok=True)
    conns = {(c.get("server", "").lower(), c.get("database", "").lower()): c
             for c in parse_connections_yaml(connections_file)}
    for (server, database), group in group_pending(tables).items():
        conn = conns.get((server.lower(), database.lower()))
        if not conn:
            log.info("No live connection defined for %s/%s; it stays pending", server, database)
            continue
        p = prefix(server, database)
        try:
            cnx = connect(conn)
            cur = cnx.cursor()
            for kind, q in queries_for(group).items():
                cur.execute(q)
                _write_cursor_csv(cur, folder / f"{p}{SUFFIXES[kind]}")
            if export_data:
                for fname, q in data_queries_for(group):
                    cur.execute(q)
                    _write_cursor_csv(cur, folder / fname)
            cnx.close()
        except SystemExit:
            raise
        except Exception as exc:  # noqa: BLE001 - never log the connection string
            warnings.add("file", f"{server}/{database}", f"Live metadata query failed: {type(exc).__name__}")
    return folder
