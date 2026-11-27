"""Config table identification, SQL table extraction, metadata request/load, DDL and secrecy."""
from __future__ import annotations

import pytest

from adf_discovery_agent import sql_tables
from adf_discovery_agent.__main__ import run_scan
from adf_discovery_agent.config_tables import identify_config_tables, source_location
from adf_discovery_agent.loader import load_estate
from adf_discovery_agent.models import LinkedService
from adf_discovery_agent.warnings_log import WarningsLog
from conftest import META, REPO, read_csv
from fixtures.make_fixtures import FIXTURE_DATA_VALUE, FIXTURE_PASSWORD, FIXTURE_USER


def tables():
    w = WarningsLog()
    return identify_config_tables(load_estate(REPO, w), w), w


def test_roles_loop_driver_and_single_value():
    t, _ = tables()
    assert t["ls_azsql|etl|config"].roles == {"loop_driver"}
    assert t["ls_azsql|etl|watermark"].roles == {"loop_driver"}
    assert t["ls_azsql|dbo|orders"].roles == {"single_value"}
    assert t["ls_sqlonprem|etl|watermark"].roles == {"single_value"}  # firstRowOnly absent -> ADF default true
    assert t["ls_azsql|etl|o'brien"].roles == {"single_value"}


def test_access_methods_and_statuses():
    t, w = tables()
    assert t["ls_azsql|etl|config"].access_methods == {"query"}
    assert t["ls_sqlonprem|etl|watermark"].access_methods == {"table"}
    proc = t["ls_azsql|proc|etl.usp_get_config"]
    assert (proc.access_methods, proc.ddl_status, proc.source_procedure) == ({"stored_procedure"}, "PROC_SOURCE",
                                                                           "etl.usp_get_config")
    assert (proc.schema, proc.table) == ("UNRESOLVED", "UNRESOLVED")
    expr = t["ls_azsql|unresolved|unresolved"]
    assert expr.access_methods == {"expression"} and expr.ddl_status == "UNRESOLVED"
    assert t["ls_azsql|etl|config"].ddl_status == "PENDING_METADATA"
    assert "ls_azsql|etl|load_log" in t  # tables inside the CTE body are real tables
    assert "ls_azsql|dbo|recent" not in t  # CTE names are excluded
    assert any("access method: expression" in x.message for x in w.items)


def test_dedup_merges_lookups():
    t, _ = tables()
    # etl.config is read once in PL_Config; sales_tables/file_list are separate tables
    assert t["ls_azsql|etl|config"].lookup_activities == {"PL_Config.GetConfig"}
    assert t["ls_azsql|etl|config"].sample_query.startswith("WITH recent AS")


SQL_CASES = [
    ("SELECT * FROM cfg", {("", "dbo", "cfg")}),
    ("select * from etl.config", {("", "etl", "config")}),
    ("select * from ctl.etl.config", {("ctl", "etl", "config")}),
    ("select * from [etl].[config] c join \"etl\".\"watermark\" w on 1=1",
     {("", "etl", "config"), ("", "etl", "watermark")}),
    ("select * from a.b x inner join c.d y on x.i=y.i left join e z on 1=1",
     {("", "a", "b"), ("", "c", "d"), ("", "dbo", "e")}),
    ("select * from (select id from etl.inner_t) s", {("", "etl", "inner_t")}),
    ("with x as (select * from etl.src), y as (select * from x) select * from y join etl.t2 on 1=1",
     {("", "etl", "src"), ("", "etl", "t2")}),
]


@pytest.mark.parametrize("use_sqlglot", [False, pytest.param(True, marks=pytest.mark.skipif(
    not sql_tables.HAS_SQLGLOT, reason="sqlglot not installed"))])
@pytest.mark.parametrize("sql,expected", SQL_CASES)
def test_table_extraction(sql, expected, use_sqlglot):
    got = {(r.database, r.schema, r.table) for r in sql_tables.extract_tables(sql, use_sqlglot)}
    assert {tuple(x.lower() for x in g) for g in got} == {tuple(x.lower() for x in e) for e in expected}


def test_regex_fallback_when_sqlglot_missing(monkeypatch):
    monkeypatch.setattr(sql_tables, "HAS_SQLGLOT", False)
    refs = sql_tables.extract_tables("select * from [etl].[config]")
    assert [(r.schema, r.table) for r in refs] == [("etl", "config")]


def test_server_database_parsing():
    assert source_location(LinkedService("a", "AzureSqlDatabase", type_properties={
        "server": "s1.database.windows.net", "database": "d1"})) == ("s1.database.windows.net", "d1")
    assert source_location(LinkedService("b", "SqlServer", type_properties={
        "connectionString": "Server=tcp:s2,1433;Database=d2;User ID=u;Password=p"})) == ("s2", "d2")
    assert source_location(LinkedService("c", "SqlServer", type_properties={
        "connectionString": "Data Source=s3;Initial Catalog=d3;Integrated Security=True"})) == ("s3", "d3")
    assert source_location(LinkedService("d", "AzureSqlDatabase", type_properties={
        "connectionString": {"type": "AzureKeyVaultSecret", "secretName": "x"}})) == ("UNRESOLVED", "UNRESOLVED")
    assert source_location(LinkedService("e", "AzureSqlDatabase", type_properties={
        "connectionString": "Data Source=@{linkedService().server};Initial Catalog=x"})) == \
        ("UNRESOLVED", "UNRESOLVED")


def _all_output_text(folder) -> str:
    chunks = []
    for p in folder.rglob("*"):
        if p.is_file():
            if p.suffix == ".xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(p)
                chunks += [str(c) for ws in wb for row in ws.iter_rows(values_only=True) for c in row if c]
            else:
                chunks.append(p.read_text(encoding="utf-8-sig", errors="replace"))
    return "\n".join(chunks)


@pytest.mark.parametrize("which", ["scan_offline", "scan_with_metadata"])
def test_no_secrets_in_outputs(which, request):
    res = request.getfixturevalue(which)
    text = _all_output_text(res.output)
    assert FIXTURE_PASSWORD not in text
    assert FIXTURE_USER not in text
    assert "Data Source=" not in text and "AccountKey" not in text
    assert FIXTURE_DATA_VALUE not in text and "tok2" not in text


def test_metadata_request_scripts(scan_offline):
    folder = scan_offline.output / "source_metadata_request"
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["README.md", "fixture-sql.database.windows.net__etl_db__data.sql",
                     "fixture-sql.database.windows.net__etl_db__metadata.sql",
                     "onprem-sql01__etl_control__data.sql", "onprem-sql01__etl_control__metadata.sql"]
    meta = (folder / "fixture-sql.database.windows.net__etl_db__metadata.sql").read_text(encoding="utf-8-sig")
    assert "('etl', 'o''brien')" in meta
    assert "('etl', 'config')" in meta and "('dbo', 'orders')" in meta
    assert "watermark" in meta and "usp_get_config" not in meta and "UNRESOLVED" not in meta
    onprem = (folder / "onprem-sql01__etl_control__metadata.sql").read_text(encoding="utf-8-sig")
    assert "VALUES ('etl', 'watermark')) AS v" in onprem and "config" not in onprem.split("VALUES")[1].split(")")[0]
    for suffix in ("__columns.csv", "__primary_keys.csv", "__row_counts.csv"):
        assert f"-- Output file: onprem-sql01__etl_control{suffix}" in onprem
    data = (folder / "onprem-sql01__etl_control__data.sql").read_text(encoding="utf-8-sig")
    assert "SELECT * FROM [etl].[watermark];" in data and "etl_control.etl.watermark.csv" in data
    readme = (folder / "README.md").read_text(encoding="utf-8-sig")
    assert "read-only" in readme and "optional" in readme.lower()


def test_metadata_loading(scan_with_metadata):
    out = scan_with_metadata.output
    rows = {r["config_table_id"]: r for r in read_csv(out / "config_tables.csv")}
    cfg = rows["ls_azsql|etl|config"]
    assert cfg["ddl_status"] == "METADATA_LOADED"
    assert (cfg["column_count"], cfg["row_count"], cfg["primary_key"]) == ("6", "10", "id")
    assert cfg["sensitive_columns"] == "api_token"
    assert cfg["data_file"] == "etl_db.etl.config.csv"
    assert rows["ls_azsql|etl|watermark"]["ddl_status"] == "TABLE_NOT_FOUND_IN_METADATA"
    assert rows["ls_sqlonprem|etl|watermark"]["ddl_status"] == "PENDING_METADATA"
    cols = read_csv(out / "config_table_columns.csv")
    assert len(cols) == 6
    by = {c["column_name"]: c for c in cols}
    assert by["table_name"]["max_length"] == "MAX"
    assert (by["id"]["is_identity"], by["id"]["identity_seed"], by["id"]["is_primary_key"]) == ("true", "1", "true")
    assert by["api_token"]["is_sensitive"] == "true" and by["id"]["is_sensitive"] == "false"
    assert by["load_flag"]["is_nullable"] == "false" and by["amount"]["is_nullable"] == "true"
    warns = read_csv(out / "warnings.csv")
    assert any("api_token" in w["message"] for w in warns)
    assert any("differs by more than 10%" in w["message"] for w in warns)
    # request regenerated only for databases still pending
    req = sorted(p.name for p in (out / "source_metadata_request").iterdir())
    assert not any("fixture-sql" in n for n in req) and any("onprem-sql01" in n for n in req)


def test_reconstructed_ddl(scan_with_metadata):
    out = scan_with_metadata.output
    ddl_path = out / "source_ddl" / "fixture-sql.database.windows.net__etl_db" / "etl.config.sql"
    ddl = ddl_path.read_text(encoding="utf-8-sig")
    assert ddl.startswith("-- RECONSTRUCTED FROM SOURCE METADATA BY ADF Discovery Agent. FOR REFERENCE ONLY.")
    assert "CREATE TABLE [etl].[config]" in ddl
    assert "[id] int IDENTITY(1, 1) NOT NULL" in ddl
    assert "[table_name] nvarchar(MAX) NOT NULL" in ddl
    assert "[load_flag] bit NOT NULL DEFAULT ((1))" in ddl
    assert "[amount] decimal(18, 2) NULL" in ddl and "[updated_at] datetime2(7) NULL" in ddl
    assert "PRIMARY KEY ([id])" in ddl
    row = [r for r in read_csv(out / "config_tables.csv") if r["config_table_id"] == "ls_azsql|etl|config"][0]
    assert row["source_ddl_file"] == "source_ddl/fixture-sql.database.windows.net__etl_db/etl.config.sql"


class FakeCursor:
    """Serves the fixture metadata CSVs as if they were query results."""

    def __init__(self):
        import csv
        self._csv = csv
        self.description = None
        self._rows = []

    def execute(self, sql):
        assert sql.lstrip().upper().startswith(("WITH", "SELECT", "--"))
        kind = ("columns" if "INFORMATION_SCHEMA.COLUMNS" in sql else "primary_keys" if "PRIMARY KEY" in sql
                else "row_counts" if "sys.partitions" in sql else None)
        if kind is None:
            self.description, self._rows = [("x",)], []
            return
        path = META / f"fixture-sql.database.windows.net__etl_db__{kind}.csv"
        with open(path, encoding="utf-8") as f:
            rows = list(self._csv.reader(f))
        self.description = [(h,) for h in rows[0]]
        self._rows = rows[1:]

    def fetchall(self):
        return self._rows


class FakeConn:
    def cursor(self):
        return FakeCursor()

    def close(self):
        pass


def test_live_mode_matches_offline(tmp_path, scan_with_metadata):
    conns = tmp_path / "connections.yaml"
    conns.write_text("connections:\n  - server: fixture-sql.database.windows.net\n    database: etl_db\n"
                     "    driver: \"ODBC Driver 18 for SQL Server\"\n    authentication: ActiveDirectoryInteractive\n")
    res = run_scan(REPO, tmp_path / "live", live_metadata=str(conns), live_connect=lambda c: FakeConn(),
                   formats={"csv"})
    live = read_csv(res.output / "config_table_columns.csv")
    offline = read_csv(scan_with_metadata.output / "config_table_columns.csv")
    assert live == offline
    assert (res.output / "source_metadata" / "fixture-sql.database.windows.net__etl_db__columns.csv").is_file()
