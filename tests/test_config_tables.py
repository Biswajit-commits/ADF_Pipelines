"""Config table tests (Section 7.11).

Covers identification (roles, access methods, deduplication), SQL table extraction with and
without sqlglot, server and database parsing, metadata request scripts, loading returned
metadata, reconstructed DDL, and the guarantee that secrets and data values never appear
in any output.
"""

from __future__ import annotations

import builtins
import importlib

import pytest

from adf_discovery_agent import sql_tables
from adf_discovery_agent.config_tables import server_and_database
from conftest import read_csv
from make_fixtures import DATA_SECRET, FIXTURE_PASSWORD, FIXTURE_USER

# (query, expected (database, schema, table) references). Covers the cases required by
# spec Section 10: plain, schema-qualified, three-part and quoted names, joins, subqueries and CTEs.
QUERIES = [
    ("SELECT * FROM config", [("", "dbo", "config")]),
    ("SELECT * FROM etl.config", [("", "etl", "config")]),
    ("SELECT * FROM etl_db.etl.config", [("etl_db", "etl", "config")]),
    ("SELECT * FROM [etl].[my config]", [("", "etl", "my config")]),
    ('SELECT * FROM "etl"."cfg"', [("", "etl", "cfg")]),
    ("SELECT * FROM etl.a JOIN etl.b ON 1=1 LEFT JOIN [dbo].[c] ON 1=1",
     [("", "etl", "a"), ("", "etl", "b"), ("", "dbo", "c")]),
    ("SELECT * FROM (SELECT * FROM etl.inner_t) q", [("", "etl", "inner_t")]),
    ("WITH x AS (SELECT * FROM etl.src) SELECT * FROM x", [("", "etl", "src")]),
]


@pytest.mark.parametrize("query,expected", QUERIES)
def test_table_extraction_regex(query, expected) -> None:
    """The regex fallback extracts the expected tables for each sample query."""
    assert sorted(sql_tables.extract_tables(query, use_sqlglot=False)) == sorted(expected)


@pytest.mark.parametrize("query,expected", QUERIES)
def test_table_extraction_sqlglot(query, expected) -> None:
    """sqlglot extracts the same tables (skipped when sqlglot is not installed)."""
    pytest.importorskip("sqlglot")
    assert sorted(sql_tables.extract_tables(query, use_sqlglot=True)) == sorted(expected)


def test_regex_fallback_without_sqlglot(monkeypatch) -> None:
    """With sqlglot made unimportable, the module falls back to the regex and still works.

    The import is blocked by patching builtins.__import__ and reloading the module; the
    finally block restores the real import so other tests are not affected.
    """
    real = builtins.__import__

    def fake(name, *a, **k):
        """Stand-in for __import__ that raises ImportError for sqlglot only."""
        if name.startswith("sqlglot"):
            raise ImportError
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    mod = importlib.reload(sql_tables)
    try:
        assert mod.HAVE_SQLGLOT is False
        assert mod.extract_tables("SELECT * FROM [etl].[config]") == [("", "etl", "config")]
    finally:
        monkeypatch.setattr(builtins, "__import__", real)
        importlib.reload(sql_tables)


def _cfg(scan):
    """Index config_tables.csv rows from a scan by config_table_id."""
    return {r["config_table_id"]: r for r in read_csv(scan["out"] / "config_tables.csv")}


def test_roles_and_access_methods(scan) -> None:
    """Roles, access methods, merging, CTE exclusion, procedure and expression rows, and server parsing."""
    cfg = _cfg(scan)
    assert cfg["ls_azsql|etl|config"]["roles"] == "loop_driver;other"  # LkpTable has firstRowOnly false
    assert cfg["ls_azsql|etl|config"]["access_methods"] == "query;table"  # merged with LkpTable (table method)
    assert cfg["ls_azsql|etl|config"]["pipelines"] == "PL_Config;PL_Load_Sales"
    assert cfg["ls_azsql|dbo|watermark"]["roles"] == "single_value"
    assert "ls_azsql|dbo|x" not in cfg  # CTE name excluded
    assert "ls_azsql|etl|src" in cfg
    proc = cfg["ls_azsql|unresolved|unresolved:etl.usp_get_config"]
    assert (proc["ddl_status"], proc["source_procedure"], proc["table"]) == ("PROC_SOURCE", "etl.usp_get_config",
                                                                            "UNRESOLVED")
    expr = cfg["ls_azsql|unresolved|unresolved"]
    assert expr["access_methods"] == "expression" and expr["ddl_status"] == "UNRESOLVED"
    assert cfg["ls_kv_sql|dbo|kv_table"]["server"] == "UNRESOLVED"
    assert cfg["ls_onprem_sql|cfg|jobs"]["server"] == "onprem-sql01"
    assert cfg["ls_onprem_sql|cfg|jobs"]["ddl_status"] == "PENDING_METADATA"


def test_server_database_parsing() -> None:
    """Server and database come from properties or connection strings; Key Vault and expressions are UNRESOLVED."""
    cs = f"Server=tcp:a.database.windows.net,1433;Database=db1;User ID={FIXTURE_USER};Password={FIXTURE_PASSWORD}"
    assert server_and_database({"connectionString": cs}) == ("a.database.windows.net", "db1")
    assert server_and_database({"server": "s1", "database": "d1"}) == ("s1", "d1")
    assert server_and_database({"connectionString": {"type": "AzureKeyVaultSecret"}}) == ("UNRESOLVED", "UNRESOLVED")
    assert server_and_database({"connectionString": "@{linkedService().cs}"}) == ("UNRESOLVED", "UNRESOLVED")


def _all_output_text(out) -> str:
    """Concatenate the text of every output file (including Excel cell values) for leak checks."""
    text = []
    for p in out.rglob("*"):
        if p.is_file():
            if p.suffix == ".xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(p)
                text += [str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]
            else:
                text.append(p.read_text(encoding="utf-8-sig", errors="ignore"))
    return "\n".join(text)


def test_no_secrets_in_outputs(scan, scan_meta) -> None:
    """No fixture password, user name or connection string text appears in any output file."""
    for s in (scan, scan_meta):
        text = _all_output_text(s["out"])
        assert FIXTURE_PASSWORD not in text
        assert FIXTURE_USER not in text
        assert "Initial Catalog" not in text and "Data Source=" not in text


def test_metadata_request_scripts(scan) -> None:
    """Request scripts list only the pending tables, escape quotes, and name every output file."""
    req = scan["out"] / "source_metadata_request"
    sql = (req / "fixture-sql.database.windows.net__etl_db__metadata.sql").read_text(encoding="utf-8-sig")
    values = sql.split("VALUES ", 1)[1].split(")) AS v", 1)[0] + ")"
    assert values == ("('dbo', 'o''brien'), ('dbo', 'watermark'), ('etl', 'config'), ('etl', 'hr_config'), "
                      "('etl', 'src')")
    assert sql.count("-- Output file: fixture-sql.database.windows.net__etl_db__") == 3
    data = (req / "fixture-sql.database.windows.net__etl_db__data.sql").read_text(encoding="utf-8-sig")
    assert "SELECT * FROM [etl].[config];" in data and "-- Output file: etl_db.etl.config.csv" in data
    assert "kv_table" not in sql  # UNRESOLVED server not requested
    assert (req / "onprem-sql01__erp__metadata.sql").is_file()
    assert (req / "README.md").is_file()


def test_metadata_loading(scan_meta) -> None:
    """Loaded metadata sets ddl_status, fills columns, flags sensitive columns and writes the DDL file."""
    out = scan_meta["out"]
    cfg = _cfg(scan_meta)
    c = cfg["ls_azsql|etl|config"]
    assert c["ddl_status"] == "METADATA_LOADED"
    assert (c["column_count"], c["row_count"], c["primary_key"]) == ("5", "3", "id")
    assert c["sensitive_columns"] == "api_password"
    assert c["data_file"] == "etl_db.etl.config.csv"
    assert c["source_ddl_file"] == "source_ddl/fixture-sql.database.windows.net__etl_db/etl.config.sql"
    assert cfg["ls_azsql|dbo|watermark"]["ddl_status"] == "METADATA_LOADED"
    assert cfg["ls_azsql|etl|hr_config"]["ddl_status"] == "TABLE_NOT_FOUND_IN_METADATA"
    assert cfg["ls_onprem_sql|cfg|jobs"]["ddl_status"] == "PENDING_METADATA"
    cols = read_csv(out / "config_table_columns.csv")
    assert len(cols) == 6
    by = {x["column_name"]: x for x in cols}
    assert by["api_password"]["is_sensitive"] == "true" and by["api_password"]["max_length"] == "MAX"
    assert by["id"]["is_identity"] == "true" and by["id"]["is_primary_key"] == "true"
    ddl = (out / c["source_ddl_file"]).read_text(encoding="utf-8-sig")
    assert ddl.startswith("-- RECONSTRUCTED FROM SOURCE METADATA BY ADF Discovery Agent. FOR REFERENCE ONLY.")
    assert "[id] int IDENTITY(1, 1) NOT NULL" in ddl
    assert "[api_password] nvarchar(MAX) NULL" in ddl
    assert "[amount] decimal(18, 2) NULL DEFAULT ((0))" in ddl
    assert "PRIMARY KEY ([id])" in ddl
    warns = " ".join(w["message"] for w in read_csv(out / "warnings.csv"))
    assert "api_password" in warns
    # Only still-pending databases are requested again.
    req = out / "source_metadata_request"
    assert (req / "onprem-sql01__erp__metadata.sql").is_file()
    assert not (req / "fixture-sql.database.windows.net__etl_db__metadata.sql").exists()


def test_data_values_never_reported(scan_meta) -> None:
    """Values from returned data files never appear in any output."""
    assert DATA_SECRET not in _all_output_text(scan_meta["out"])
