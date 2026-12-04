"""Config table metadata: request scripts, loading returned files, live mode and reconstructed source DDL.

source_metadata.py gets the structure of the config tables found by config_tables.py: columns, primary keys and row counts. 

There are two ways to get it, and it then rebuilds a reference CREATE TABLE script for each table.

The two ways (spec Section 7.11)
    1. Offline (default): write SQL scripts to source_metadata_request/ for the client DBA
       to run, then load the CSV files they return with --source-metadata.
    2. Live (optional, --live-metadata): connect read-only with pyodbc, run the same
       queries and write the same CSV files into <output>/source_metadata/. Both ways then
       go through load_metadata(), so identical data gives identical outputs.

Outputs
    - config_table_columns.csv rows (returned by load_metadata()).
    - Updated config table rows (ddl_status, column_count, row_count, primary_key, ...).
    - source_ddl/<server>__<database>/<schema>.<table>.sql reference scripts.

Data protection
    Data export files are only counted, never copied into any report. Sensitive-looking
    column names are flagged, and credentials are never logged or written out.
"""

from __future__ import annotations

import csv
import logging
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .warnings_log import WarningsLog

log = logging.getLogger("adf_discovery_agent")

# Column names that suggest secrets. Matching is by substring, so "api_password" also matches.
SENSITIVE = re.compile(r"password|pwd|secret|token|apikey|api_key|connectionstring|connection_string|"
                       r"accountkey|account_key|sas", re.IGNORECASE)

# Data type groups that need a size suffix in reconstructed DDL.
LENGTH_TYPES = {"char", "varchar", "nchar", "nvarchar", "binary", "varbinary"}
PRECISION_SCALE_TYPES = {"decimal", "numeric"}
DATETIME_PRECISION_TYPES = {"datetime2", "time", "datetimeoffset"}
README_NAME = "README.md"


def safe(name: str) -> str:
    """File-name-safe server or database name (characters outside [A-Za-z0-9_.-] become "_")."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def prefix(server: str, database: str) -> str:
    """File name prefix for one server and database, e.g. "myserver__etl_db"."""
    return f"{safe(server)}__{safe(database)}"


def _values(tables: list[tuple[str, str]]) -> str:
    """VALUES list with single quotes escaped by doubling.

    Escaping matters because schema or table names can contain quotes, e.g. o'brien.
    """
    return ", ".join("('{}', '{}')".format(s.replace("'", "''"), t.replace("'", "''")) for s, t in tables)


def _wanted(tables: list[tuple[str, str]]) -> str:
    """The shared 'wanted' CTE that restricts each metadata query to the config tables."""
    return ("WITH wanted (table_schema, table_name) AS (\n"
            f"  SELECT s, t FROM (VALUES {_values(tables)}) AS v (s, t)\n)\n")


def metadata_queries(tables: list[tuple[str, str]]) -> dict[str, str]:
    """The three metadata queries (Section 7.11.3) keyed by output kind.

    Args:
        tables: (schema, table) pairs for one database.

    Returns:
        {"columns": ..., "primary_keys": ..., "row_counts": ...}. The keys are also the
        suffixes of the expected CSV file names. All queries are read-only SELECTs.
    """
    w = _wanted(tables)
    obj = "QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)"
    return {
        "columns": w + (
            "SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.ORDINAL_POSITION, c.DATA_TYPE,\n"
            "       c.CHARACTER_MAXIMUM_LENGTH, c.NUMERIC_PRECISION, c.NUMERIC_SCALE, c.DATETIME_PRECISION,\n"
            "       c.IS_NULLABLE, c.COLUMN_DEFAULT,\n"
            f"       COLUMNPROPERTY(OBJECT_ID({obj}),\n"
            "                      c.COLUMN_NAME, 'IsIdentity') AS IS_IDENTITY,\n"
            f"       IDENT_SEED({obj}) AS IDENT_SEED,\n"
            f"       IDENT_INCR({obj}) AS IDENT_INCR\n"
            "FROM INFORMATION_SCHEMA.COLUMNS AS c\n"
            "JOIN wanted AS w ON c.TABLE_SCHEMA = w.table_schema AND c.TABLE_NAME = w.table_name\n"
            "ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION;\n"),
        "primary_keys": w + (
            "SELECT kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.COLUMN_NAME, kcu.ORDINAL_POSITION\n"
            "FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS AS tc\n"
            "JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE AS kcu\n"
            "  ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME\n"
            " AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA\n"
            " AND tc.TABLE_NAME = kcu.TABLE_NAME\n"
            "JOIN wanted AS w ON kcu.TABLE_SCHEMA = w.table_schema AND kcu.TABLE_NAME = w.table_name\n"
            "WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'\n"
            "ORDER BY kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.ORDINAL_POSITION;\n"),
        "row_counts": w + (
            "SELECT s.name AS TABLE_SCHEMA, t.name AS TABLE_NAME, SUM(p.rows) AS ROW_COUNT\n"
            "FROM sys.tables AS t\n"
            "JOIN sys.schemas AS s ON t.schema_id = s.schema_id\n"
            "JOIN sys.partitions AS p ON p.object_id = t.object_id AND p.index_id IN (0, 1)\n"
            "JOIN wanted AS w ON s.name = w.table_schema AND t.name = w.table_name\n"
            "GROUP BY s.name, t.name;\n"),
    }


def data_query(schema: str, table: str) -> str:
    """Optional data export query for one table, with "]" escaped inside bracketed names."""
    return "SELECT * FROM [{}].[{}];".format(schema.replace("]", "]]"), table.replace("]", "]]"))


def data_file_name(database: str, schema: str, table: str) -> str:
    """Expected name of a returned data file: <database>.<schema>.<table>.csv."""
    return f"{database}.{schema}.{table}.csv"


def pending_groups(rows: list[dict[str, Any]]) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """(server, database) -> sorted distinct (schema, table) for PENDING_METADATA rows.

    Each group becomes one metadata script, because a DBA runs scripts per database.
    """
    groups: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for r in rows:
        if r["ddl_status"] == "PENDING_METADATA":
            groups[(r["server"], r["database"])].add((r["schema"], r["table"]))
    return {k: sorted(v) for k, v in sorted(groups.items())}


def write_metadata_request(out_dir: Path, rows: list[dict[str, Any]]) -> bool:
    """Write source_metadata_request/ for pending databases. Returns True if written.

    For each pending server and database it writes a metadata script and an optional data
    script, plus one README.md with instructions for the DBA. Databases whose metadata has
    already been loaded are no longer pending, so they are not requested again.

    Returns:
        False (and writes nothing) when no config table is PENDING_METADATA.
    """
    groups = pending_groups(rows)
    if not groups:
        return False
    req = out_dir / "source_metadata_request"
    req.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Config table metadata request", "",
        "The ADF Discovery Agent found control (config) tables that ADF pipelines read at runtime. "
        "Please run the scripts below with a read-only login and return the results.", "",
        "## What to run", "",
        "| Server | Database | Metadata script | Optional data script | Tables |", "|---|---|---|---|---|"]
    for (server, db), tables in groups.items():
        p = prefix(server, db)
        q = metadata_queries(tables)

        # Each query is preceded by a comment naming the CSV file to save its result to.
        meta = [f"-- ADF Discovery Agent metadata request for server {server}, database {db}",
                f"-- Run against database: {db}", ""]
        for kind in ("columns", "primary_keys", "row_counts"):
            meta += [f"-- Output file: {p}__{kind}.csv", q[kind]]
        (req / f"{p}__metadata.sql").write_text("\n".join(meta), encoding="utf-8-sig")
        data = [f"-- OPTIONAL data export for server {server}, database {db}", f"-- Run against database: {db}", ""]
        for s, t in tables:
            data += [f"-- Output file: {data_file_name(db, s, t)}", data_query(s, t), ""]
        (req / f"{p}__data.sql").write_text("\n".join(data), encoding="utf-8-sig")
        lines.append(f"| {server} | {db} | {p}__metadata.sql | {p}__data.sql | {len(tables)} |")
    lines += [
        "", "## Instructions", "",
        "1. Connect to the server and database listed for each script, using a read-only login.",
        "2. Run each `__metadata.sql` script. It contains three queries; save the result of each query to the "
        "file named in the comment above it (`<server>__<database>__columns.csv`, `__primary_keys.csv`, "
        "`__row_counts.csv`).",
        "3. Optional: run each `__data.sql` script and save each result to the file named in its comment "
        "(`<database>.<schema>.<table>.csv`). Data export is optional; skip it if the data cannot be shared.",
        "4. CSV format: UTF-8, comma separated, one header row with the column names, values quoted with double "
        "quotes where needed.",
        "5. Return all files together in one folder.", "",
        "These queries target SQL Server and Azure SQL. For Azure Synapse dedicated SQL pools the row count "
        "query may need adjusting.", ""]
    (req / README_NAME).write_text("\n".join(lines), encoding="utf-8-sig")
    return True


def _read_csv(path: Path) -> list[dict[str, str]]:
    """Read a CSV with upper-cased header names.

    Upper-casing makes the loader tolerant of DBAs exporting headers in a different case.
    """
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return [{(k or "").strip().upper(): (v or "").strip() for k, v in r.items()} for r in reader]


def _count_rows(path: Path) -> int:
    """Number of data rows in a CSV (header excluded). Values are not retained."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        return max(sum(1 for _ in csv.reader(f)) - 1, 0)


def _bool(value: str) -> bool:
    """Interpret 1/YES/TRUE as True (SQL Server returns IS_NULLABLE as YES/NO and flags as 1/0)."""
    return value.strip().upper() in ("1", "YES", "TRUE", "Y")


def _num(value: str) -> Any:
    """Integer if possible, else the original string (empty stays empty).

    "NULL" is treated as empty, because some export tools write SQL NULL as that text.
    """
    if value in ("", "NULL"):
        return ""
    try:
        return int(float(value))
    except ValueError:
        return value


def load_metadata(folder: Path, rows: list[dict[str, Any]], warnings: WarningsLog) -> list[dict[str, Any]]:
    """Load returned metadata files, update config table rows and return config_table_columns rows.

    Args:
        folder: Folder with the returned CSV files (offline mode) or <output>/source_metadata (live mode).
        rows: Config table rows from config_tables.py; updated in place.
        warnings: Receives warnings for missing tables, sensitive columns and row count mismatches.

    Returns:
        One config_table_columns row per column of every table whose metadata was loaded.

    Side effects:
        Sets ddl_status to METADATA_LOADED or TABLE_NOT_FOUND_IN_METADATA, and fills
        column_count, row_count, primary_key, sensitive_columns and data_file. Tables
        whose database files are absent stay PENDING_METADATA.
    """
    folder = Path(folder)

    # File names are matched case-insensitively, because returned files are often renamed on Windows.
    files = {f.name.lower(): f for f in folder.iterdir() if f.is_file()} if folder.is_dir() else {}
    if not folder.is_dir():
        warnings.add("file", str(folder), "Source metadata folder not found")
    cache: dict[str, Any] = {}
    column_rows: list[dict[str, Any]] = []

    def kind_rows(server: str, db: str, kind: str) -> list[dict[str, str]] | None:
        """Rows of one metadata file for a database (read once and cached); None if the file is absent."""
        name = f"{prefix(server, db)}__{kind}.csv".lower()
        if name not in cache:
            cache[name] = _read_csv(files[name]) if name in files else None
        return cache[name]

    for r in rows:
        # Only tables that can have SQL metadata are matched; re-loading is allowed.
        if r["ddl_status"] not in ("PENDING_METADATA", "TABLE_NOT_FOUND_IN_METADATA", "METADATA_LOADED"):
            continue
        cols = kind_rows(r["server"], r["database"], "columns")
        if cols is None:
            continue

        # Metadata for the database was provided, so a missing table is a real finding.
        key = (r["schema"].lower(), r["table"].lower())
        mine = [c for c in cols if (c.get("TABLE_SCHEMA", "").lower(), c.get("TABLE_NAME", "").lower()) == key]
        if not mine:
            r["ddl_status"] = "TABLE_NOT_FOUND_IN_METADATA"
            warnings.add("dataset", r["config_table_id"],
                         f"Config table {r['schema']}.{r['table']} not found in metadata for database "
                         f"{r['database']}")
            continue
        pks = [p for p in kind_rows(r["server"], r["database"], "primary_keys") or []
               if (p.get("TABLE_SCHEMA", "").lower(), p.get("TABLE_NAME", "").lower()) == key]
        pk_order = {p.get("COLUMN_NAME", "").lower(): _num(p.get("ORDINAL_POSITION", ""))
                    for p in sorted(pks, key=lambda x: _num(x.get("ORDINAL_POSITION", "")) or 0)}
        counts = [c for c in kind_rows(r["server"], r["database"], "row_counts") or []
                  if (c.get("TABLE_SCHEMA", "").lower(), c.get("TABLE_NAME", "").lower()) == key]
        r["row_count"] = _num(counts[0].get("ROW_COUNT", "")) if counts else ""

        # Build one output row per column, in ordinal position order.
        sensitive = []
        mine.sort(key=lambda c: _num(c.get("ORDINAL_POSITION", "")) or 0)
        for c in mine:
            name = c.get("COLUMN_NAME", "")
            length = _num(c.get("CHARACTER_MAXIMUM_LENGTH", ""))
            is_sens = bool(SENSITIVE.search(name))
            if is_sens:
                sensitive.append(name)
                warnings.add("dataset", r["config_table_id"],
                             f"Config table column '{name}' looks sensitive; values must be handled securely")
            ident = _bool(c.get("IS_IDENTITY", ""))
            column_rows.append({
                "config_table_id": r["config_table_id"], "schema": r["schema"], "table": r["table"],
                "column_name": name, "ordinal_position": _num(c.get("ORDINAL_POSITION", "")),

                # SQL Server reports (n)varchar(max) as length -1.
                "data_type": c.get("DATA_TYPE", ""), "max_length": "MAX" if length == -1 else length,
                "numeric_precision": _num(c.get("NUMERIC_PRECISION", "")),
                "numeric_scale": _num(c.get("NUMERIC_SCALE", "")),
                "datetime_precision": _num(c.get("DATETIME_PRECISION", "")),
                "is_nullable": _bool(c.get("IS_NULLABLE", "")),
                "default_value": "" if c.get("COLUMN_DEFAULT", "") == "NULL" else c.get("COLUMN_DEFAULT", ""),
                "is_identity": ident,
                "identity_seed": _num(c.get("IDENT_SEED", "")) if ident else "",
                "identity_increment": _num(c.get("IDENT_INCR", "")) if ident else "",
                "is_primary_key": name.lower() in pk_order,
                "primary_key_ordinal": pk_order.get(name.lower(), ""), "is_sensitive": is_sens})
        r["column_count"] = len(mine)
        r["primary_key"] = [p.get("COLUMN_NAME", "") for p in
                            sorted(pks, key=lambda x: _num(x.get("ORDINAL_POSITION", "")) or 0)]
        r["sensitive_columns"] = sorted(sensitive)
        r["ddl_status"] = "METADATA_LOADED"

        # Optional data file: only its name and row count are used, never its values.
        # A difference of more than 10% from the metadata row count suggests a stale or partial export.
        dname = data_file_name(r["database"], r["schema"], r["table"]).lower()
        if dname in files:
            r["data_file"] = files[dname].name
            n = _count_rows(files[dname])
            if isinstance(r["row_count"], int) and abs(n - r["row_count"]) > 0.1 * max(r["row_count"], 1):
                warnings.add("dataset", r["config_table_id"],
                             f"Data file has {n} rows but metadata row count is {r['row_count']}")
    return column_rows


def _type_sql(c: dict[str, Any]) -> str:
    """T-SQL data type with length, precision or scale, e.g. nvarchar(MAX) or decimal(18, 2)."""
    t = str(c["data_type"]).lower()
    if t in LENGTH_TYPES and c["max_length"] != "":
        return f"{t}({c['max_length']})"
    if t in PRECISION_SCALE_TYPES and c["numeric_precision"] != "":
        return f"{t}({c['numeric_precision']}, {c['numeric_scale'] or 0})"
    if t in DATETIME_PRECISION_TYPES and c["datetime_precision"] != "":
        return f"{t}({c['datetime_precision']})"
    return t


def _q(name: str) -> str:
    """Bracket-quote an identifier, escaping "]" by doubling it."""
    return "[" + str(name).replace("]", "]]") + "]"


def write_source_ddl(out_dir: Path, rows: list[dict[str, Any]], column_rows: list[dict[str, Any]]) -> int:
    """Write reconstructed CREATE TABLE files for METADATA_LOADED tables. Returns number written.

    The files are a reference record of the source structure only. The Conversion
    Accelerator builds Snowflake DDL from config_table_columns.csv, not from these files.

    Side effects:
        Writes source_ddl/<server>__<database>/<schema>.<table>.sql and sets each row's
        source_ddl_file to that relative path.
    """
    by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in column_rows:
        by_id[c["config_table_id"]].append(c)
    n = 0
    for r in rows:
        if r["ddl_status"] != "METADATA_LOADED":
            continue
        cols = sorted(by_id[r["config_table_id"]], key=lambda c: c["ordinal_position"] or 0)

        # One line per column: type, identity, nullability and default, as returned by the source.
        lines = []
        for c in cols:
            s = f"    {_q(c['column_name'])} {_type_sql(c)}"
            if c["is_identity"]:
                s += f" IDENTITY({c['identity_seed'] or 1}, {c['identity_increment'] or 1})"
            s += " NULL" if c["is_nullable"] else " NOT NULL"
            if c["default_value"]:
                s += f" DEFAULT {c['default_value']}"
            lines.append(s)
        if r["primary_key"]:
            lines.append(f"    CONSTRAINT {_q('PK_' + r['table'])} PRIMARY KEY ("
                         + ", ".join(_q(k) for k in r["primary_key"]) + ")")
        rel = Path("source_ddl") / prefix(r["server"], r["database"]) / f"{safe(r['schema'])}.{safe(r['table'])}.sql"
        path = out_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        text = ("-- RECONSTRUCTED FROM SOURCE METADATA BY ADF Discovery Agent. FOR REFERENCE ONLY.\n"
                f"-- Server: {r['server']}  Database: {r['database']}\n"
                f"CREATE TABLE {_q(r['schema'])}.{_q(r['table'])} (\n" + ",\n".join(lines) + "\n);\n")
        path.write_text(text, encoding="utf-8-sig")
        r["source_ddl_file"] = rel.as_posix()
        n += 1
    return n


def parse_connections_yaml(path: Path) -> list[dict[str, str]]:
    """Parse the simple connections.yaml format of Section 7.11.5 (no PyYAML needed).

    Supports only the documented shape: a "connections:" list of flat "key: value" items.
    Comments and surrounding quotes are removed. The spec limits the agent to the standard
    library, which has no YAML parser.

    Returns:
        One dict per connection entry, for example {"server": ..., "database": ..., "driver": ...}.
    """
    conns: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = re.sub(r"\s+#.*$", "", raw).rstrip()
        if not line.strip() or line.strip().startswith("#") or line.strip() == "connections:":
            continue
        stripped = line.strip()

        # "- key: value" starts a new connection entry; later "key: value" lines belong to it.
        if stripped.startswith("- "):
            current = {}
            conns.append(current)
            stripped = stripped[2:].strip()
        if ":" in stripped and current is not None:
            k, v = stripped.split(":", 1)
            current[k.strip()] = v.strip().strip('"').strip("'")
    return conns


def run_live_metadata(yaml_path: Path, rows: list[dict[str, Any]], out_dir: Path, export_data: bool,
                      warnings: WarningsLog) -> Path:
    """Read metadata directly from source databases (read-only SELECTs) into <output>/source_metadata/.

    Use only with client approval. Secrets are never stored in the YAML file: user name and
    password come from environment variables (SqlPassword) or Azure AD authentication.

    Args:
        yaml_path: connections.yaml with one entry per server and database.
        rows: Config table rows; only PENDING_METADATA databases are queried.
        out_dir: Output folder; results go to its source_metadata/ subfolder.
        export_data: Also export table data (only with --export-config-data).
        warnings: Receives connection and query failures (exception type only).

    Returns:
        The folder containing the CSV files, ready for load_metadata().

    Raises:
        SystemExit: If pyodbc is not installed.
    """
    try:
        import pyodbc
    except ImportError as exc:
        raise SystemExit("--live-metadata requires the 'pyodbc' package and an installed ODBC driver.") from exc
    target = out_dir / "source_metadata"
    target.mkdir(parents=True, exist_ok=True)
    groups = pending_groups(rows)
    for conn_def in parse_connections_yaml(yaml_path):
        server, db = conn_def.get("server", ""), conn_def.get("database", "")
        tables = next((v for (s, d), v in groups.items() if s.lower() == server.lower() and d.lower() == db.lower()),
                      None)
        if not tables:
            continue

        # Build the ODBC connection string in memory only; it is never logged or written out.
        parts = [f"DRIVER={{{conn_def.get('driver', 'ODBC Driver 18 for SQL Server')}}}", f"SERVER={server}",
                 f"DATABASE={db}", "Encrypt=yes"]
        auth = conn_def.get("authentication", "ActiveDirectoryInteractive")
        if auth == "SqlPassword":
            parts += [f"UID={os.environ.get(conn_def.get('username_env', ''), '')}",
                      f"PWD={os.environ.get(conn_def.get('password_env', ''), '')}"]
        else:
            parts.append(f"Authentication={auth}")
        try:
            conn = pyodbc.connect(";".join(parts), readonly=True, timeout=60)
        except Exception as exc:  # message may contain server name only; never the connection string
            # Only the exception type is recorded; driver messages can echo connection details.
            warnings.add("linkedService", f"{server}/{db}", f"Live metadata connection failed: {type(exc).__name__}")
            continue
        log.info("Reading live metadata from %s / %s", server, db)
        try:
            # 60-second query timeout, as required by the spec.
            conn.timeout = 60
            p = prefix(server, db)
            for kind, sql in metadata_queries(tables).items():
                _export(conn, sql, target / f"{p}__{kind}.csv")
            if export_data:
                for s, t in tables:
                    _export(conn, data_query(s, t), target / data_file_name(db, s, t))
        except Exception as exc:
            warnings.add("linkedService", f"{server}/{db}", f"Live metadata query failed: {type(exc).__name__}")
        finally:
            conn.close()
    return target


def _export(conn: Any, sql: str, path: Path) -> None:
    """Run one SELECT and write the result as CSV (same format the DBA would return).

    Raises:
        ValueError: If the statement is not a SELECT (or WITH ... SELECT). This guard keeps
            live mode strictly read-only.
    """
    if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
        raise ValueError("Only SELECT statements are allowed")
    cur = conn.cursor()
    cur.execute(sql)
    headers = [d[0] for d in cur.description]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        w.writerow(headers)
        for row in cur.fetchall():
            w.writerow(["" if v is None else v for v in row])

