"""Generates the hand-made ADF JSON fixtures under tests/fixtures/repo and tests/fixtures/metadata.

Run once with: python tests/fixtures/make_fixtures.py

Purpose
    Builds a small ADF Git repository that exercises every rule the tests check, instead of
    maintaining dozens of JSON files by hand. Re-run it after changing a fixture, then
    commit the generated files.

What the fixture repository contains
    - PL_Load_Sales / PL_Load_HR: the spec Section 9 worked example (same fingerprint).
    - PL_Nested: ForEach, IfCondition, Until and Switch nested several levels deep,
      plus inactive activities.
    - PL_Simple, PL_Load_Sales, PL_OnPrem: one Low, Medium and High complexity pipeline.
    - PL_Config: Lookups covering every config table access method and role.
    - PL_Cycle, PL_Parent, PL_Script: dependency cycle, missing child pipeline, an unknown
      activity type and a pipeline name containing <script>.
    - broken.json and notes.txt: an invalid JSON file and a non-JSON file.
    - Linked services with a plain-text password (FIXTURE_PASSWORD), Key Vault secrets, a
      self-hosted runtime and a missing runtime.
    - Returned metadata files, including a data file with a marker value (DATA_SECRET).

FIXTURE_PASSWORD, FIXTURE_USER and DATA_SECRET are searched for in every output file to
prove that secrets and config table data never leak into reports.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE / "repo"
META = HERE / "metadata"
FIXTURE_PASSWORD = "FixturePassw0rd!"
FIXTURE_USER = "fixture_user"
DATA_SECRET = "SECRETDATAVALUE123"


def ref(name: str, kind: str = "DatasetReference") -> dict:
    """Build an ADF reference object, e.g. {"referenceName": "DS_X", "type": "DatasetReference"}."""
    return {"referenceName": name, "type": kind}


def dep(name: str, cond: str = "Succeeded") -> dict:
    """Build a dependsOn entry with a single dependency condition (default Succeeded)."""
    return {"activity": name, "dependencyConditions": [cond]}


def lookup(name: str, ds: str, query=None, deps=None, first_row_only=None, proc=None) -> dict:
    """Build a Lookup activity.

    Args:
        name: Activity name.
        ds: Dataset name.
        query: Optional sqlReaderQuery (a string or an expression object).
        deps: Optional dependsOn list.
        first_row_only: Optional firstRowOnly value; omitted means the ADF default (true).
        proc: Optional sqlReaderStoredProcedureName.
    """
    src: dict = {"type": "AzureSqlSource"}
    if query is not None:
        src["sqlReaderQuery"] = query
    if proc is not None:
        src["sqlReaderStoredProcedureName"] = proc
    tp: dict = {"source": src, "dataset": ref(ds)}
    if first_row_only is not None:
        tp["firstRowOnly"] = first_row_only
    return {"name": name, "type": "Lookup", "dependsOn": deps or [], "typeProperties": tp}


def copy(name: str, src: str, sink: str, deps=None) -> dict:
    """Build a Copy activity with one input (source) and one output (sink) dataset."""
    return {"name": name, "type": "Copy", "dependsOn": deps or [], "inputs": [ref(src)], "outputs": [ref(sink)],
            "typeProperties": {"source": {"type": "DelimitedTextSource"}, "sink": {"type": "AzureSqlSink"}}}


def sp(name: str, proc: str, deps=None, ls: str = "LS_AzSql") -> dict:
    """Build a SqlServerStoredProcedure activity that references a linked service directly."""
    return {"name": name, "type": "SqlServerStoredProcedure", "dependsOn": deps or [],
            "linkedServiceName": ref(ls, "LinkedServiceReference"), "typeProperties": {"storedProcedureName": proc}}


def web(name: str, deps=None) -> dict:
    """Build a WebActivity (an external call, which affects the complexity rating)."""
    return {"name": name, "type": "WebActivity", "dependsOn": deps or [],
            "typeProperties": {"url": "about:blank", "method": "POST"}}


def simple(name: str, typ: str, deps=None, **extra) -> dict:
    """Build an activity of any type with empty typeProperties; extra fields override or add keys."""
    d = {"name": name, "type": typ, "dependsOn": deps or [], "typeProperties": {}}
    d.update(extra)
    return d


def load_pipeline(name: str, names: dict, src_ds: str, table: str) -> dict:
    """Section 9 worked example, with renamable activities."""
    n = names
    return {"name": name, "properties": {"parameters": {"p_env": {"type": "string", "defaultValue": "dev"}},
            "activities": [
        lookup(n["lookup"], "DS_Sql_Generic", f"SELECT * FROM {table}", first_row_only=False),
        {"name": n["loop"], "type": "ForEach", "dependsOn": [dep(n["lookup"])],
         "typeProperties": {"isSequential": False,
                            "items": {"value": f"@activity('{n['lookup']}').output.value", "type": "Expression"},
                            "activities": [copy(n["copy"], src_ds, "DS_Sql_Generic")]}},
        sp(n["merge"], n["proc1"], [dep(n["loop"])]),
        sp(n["log"], n["proc2"], [dep(n["merge"])]),
        web(n["alert"], [dep(n["merge"], "Failed")]),
    ]}}


def pipelines() -> dict[str, dict]:
    """Return every fixture pipeline as {file name stem: pipeline JSON}.

    Each pipeline exists to exercise specific rules; see the module docstring.
    """
    sales = load_pipeline("PL_Load_Sales", {"lookup": "GetTableList", "loop": "LoopTables", "copy": "CopyToStaging",
                                            "merge": "MergeSales", "log": "LogSuccess", "alert": "SendAlert",
                                            "proc1": "usp_merge_sales", "proc2": "usp_log"},
                          "DS_Blob_File", "etl.config")
    hr = load_pipeline("PL_Load_HR", {"lookup": "ReadCfg", "loop": "EachTable", "copy": "LandHR", "merge": "MergeHR",
                                      "log": "AuditOk", "alert": "NotifyTeam", "proc1": "usp_hr_merge",
                                      "proc2": "usp_hr_audit"},
                       "DS_ADLS_File", "[etl].[hr_config]")
    nested = {"name": "PL_Nested", "properties": {"folder": {"name": "Deep/Nest"}, "variables": {"v": {"type": "String"}},
              "activities": [
        {"name": "Outer", "type": "ForEach", "typeProperties": {"isSequential": True, "batchCount": 4,
            "items": {"value": "@pipeline().parameters.x", "type": "Expression"}, "activities": [
            {"name": "Cond", "type": "IfCondition", "typeProperties": {
                "expression": {"value": "@true", "type": "Expression"},
                "ifTrueActivities": [{"name": "Repeat", "type": "Until", "typeProperties": {
                    "expression": {"value": "@true", "type": "Expression"},
                    "activities": [simple("Pause", "Wait")]}}],
                "ifFalseActivities": [simple("SetIt", "SetVariable", state="Inactive")]}}]}},
        {"name": "Route", "type": "Switch", "typeProperties": {
            "on": {"value": "@pipeline().parameters.mode", "type": "Expression"},
            "cases": [{"value": "A", "activities": [copy("CaseCopy", "DS_Blob_File", "DS_Sql_Table")]},
                      {"value": "B", "activities": [simple("CaseWait", "Wait")]}],
            "defaultActivities": [simple("Boom", "Fail", state="Inactive", onInactiveMarkAs="Skipped")]}},
    ]}}
    simple_pl = {"name": "PL_Simple", "properties": {"activities": [
        simple("Meta", "GetMetadata", typeProperties={"dataset": ref("DS_Blob_File")}),
        simple("Remove", "Delete", [dep("Meta")], typeProperties={"dataset": ref("DS_Blob_File")}),
        simple("Check", "Validation", [dep("Remove")], typeProperties={"dataset": ref("DS_Blob_File")}),
        simple("RunScript", "Script", [dep("Check")], linkedServiceName=ref("LS_AzSql", "LinkedServiceReference")),
        simple("Missing", "Lookup", typeProperties={"dataset": ref("DS_DoesNotExist"), "source": {}}),
        simple("NoLs", "Lookup", typeProperties={"dataset": ref("DS_MissingLS"), "source": {}}),
    ]}}
    parent = {"name": "PL_Parent", "properties": {"activities": [
        simple("RunSales", "ExecutePipeline", typeProperties={"pipeline": ref("PL_Load_Sales", "PipelineReference"),
                                                              "waitOnCompletion": False}),
        simple("RunGhost", "ExecutePipeline", typeProperties={"pipeline": ref("PL_Ghost", "PipelineReference")}),
    ]}}
    onprem = {"name": "PL_OnPrem", "properties": {"activities": [
        copy("FromErp", "DS_OnPrem_Table", "DS_Blob_File"),
        simple("Transform", "ExecuteDataFlow", [dep("FromErp")],
               typeProperties={"dataflow": ref("DF_One", "DataFlowReference")}),
    ]}}
    config = {"name": "PL_Config", "properties": {"activities": [
        lookup("LkpWatermark", "DS_Sql_Generic",
               "WITH x AS (SELECT * FROM etl.src) SELECT * FROM x JOIN dbo.watermark w ON 1=1 "
               "JOIN (SELECT 1 AS a) s ON 1=1"),
        lookup("LkpProc", "DS_Sql_Generic", proc="etl.usp_get_config"),
        lookup("LkpTable", "DS_Sql_Table", first_row_only=False),
        lookup("LkpExpr", "DS_Sql_Generic", {"value": "@concat('SELECT * FROM ', pipeline().parameters.t)",
                                             "type": "Expression"}),
        lookup("LkpKV", "DS_KV", "SELECT * FROM dbo.kv_table"),
        lookup("LkpQuote", "DS_Sql_Generic", "SELECT * FROM dbo.[o'brien]"),
        lookup("LkpOnPrem", "DS_OnPrem_Table", "SELECT * FROM cfg.jobs"),
    ]}}
    cycle = {"name": "PL_Cycle", "properties": {"activities": [
        simple("A", "Wait", [dep("B")]), simple("B", "Wait", [dep("A")]), simple("C", "Wait", [dep("Nope")]),
    ]}}
    script = {"name": "PL_<script>alert(1)</script>", "properties": {"activities": [
        simple("Fancy", "FancyNewActivity"),
        copy("ToWeird", "DS_Blob_File", "DS_Weird"),
        simple("Callout", "WebActivity", linkedServiceName=ref("LS_Rest", "LinkedServiceReference")),
    ]}}
    empty = {"name": "PL_Empty", "properties": {"activities": []}}
    return {"PL_Load_Sales": sales, "PL_Load_HR": hr, "PL_Nested": nested, "PL_Simple": simple_pl,
            "PL_Parent": parent, "PL_OnPrem": onprem, "PL_Config": config, "PL_Cycle": cycle,
            "PL_Script": script, "PL_Empty": empty}


def main() -> None:
    """Write all fixture files to disk (repository objects and returned metadata).

    Side effects:
        Overwrites files under tests/fixtures/repo and tests/fixtures/metadata.
    """
    files: dict[str, dict] = {}
    for n, p in pipelines().items():
        files[f"pipeline/{n}.json"] = p
    ds = {"DS_Sql_Table": ("AzureSqlTable", "LS_AzSql", {"schema": "etl", "table": "config"}),
          "DS_Sql_Generic": ("AzureSqlTable", "LS_AzSql", {}),
          "DS_Blob_File": ("DelimitedText", "LS_Blob", {}), "DS_ADLS_File": ("DelimitedText", "LS_ADLS", {}),
          "DS_OnPrem_Table": ("SqlServerTable", "LS_OnPrem_Sql", {"tableName": "[cfg].[jobs]"}),
          "DS_MissingLS": ("AzureSqlTable", "LS_Nope", {}), "DS_KV": ("AzureSqlTable", "LS_KV_Sql", {}),
          "DS_Rest": ("RestResource", "LS_Rest", {}), "DS_Weird": ("Binary", "LS_Weird", {})}
    for n, (t, ls, tp) in ds.items():
        props = {"type": t, "linkedServiceName": ref(ls, "LinkedServiceReference"), "typeProperties": tp}
        if n == "DS_Sql_Generic":
            props["parameters"] = {"tbl": {"type": "string"}}
        files[f"dataset/{n}.json"] = {"name": n, "properties": props}
    cs = (f"Data Source=tcp:fixture-sql.database.windows.net,1433;Initial Catalog=etl_db;User ID={FIXTURE_USER};"
          f"Password={FIXTURE_PASSWORD};")
    lss = {
        "LS_AzSql": {"type": "AzureSqlDatabase", "typeProperties": {"connectionString": cs}},
        "LS_Blob": {"type": "AzureBlobStorage", "typeProperties": {"connectionString": "DefaultEndpointsProtocol=https"}},
        "LS_ADLS": {"type": "AzureBlobFS", "connectVia": ref("IR_Managed", "IntegrationRuntimeReference"),
                    "typeProperties": {"url": "about:blank"}},
        "LS_OnPrem_Sql": {"type": "SqlServer", "connectVia": ref("IR_SelfHosted", "IntegrationRuntimeReference"),
                          "typeProperties": {"server": "onprem-sql01", "database": "erp", "userName": FIXTURE_USER,
                                             "password": {"type": "AzureKeyVaultSecret", "secretName": "pw",
                                                          "store": ref("LS_KV", "LinkedServiceReference")}}},
        "LS_KV_Sql": {"type": "AzureSqlDatabase", "typeProperties": {"connectionString": {
            "type": "AzureKeyVaultSecret", "secretName": "cs", "store": ref("LS_KV", "LinkedServiceReference")}}},
        "LS_Rest": {"type": "RestService", "connectVia": ref("IR_Missing", "IntegrationRuntimeReference"),
                    "parameters": {"base": {"type": "String"}}, "typeProperties": {}},
        "LS_Weird": {"type": "SomeNewStore", "typeProperties": {}},
    }
    for n, p in lss.items():
        files[f"linkedService/{n}.json"] = {"name": n, "properties": p}
    files["integrationRuntime/IR_SelfHosted.json"] = {"name": "IR_SelfHosted", "properties": {"type": "SelfHosted"}}
    files["integrationRuntime/IR_Managed.json"] = {"name": "IR_Managed", "properties": {"type": "Managed"}}
    files["trigger/TR_Daily.json"] = {"name": "TR_Daily", "properties": {
        "type": "ScheduleTrigger", "runtimeState": "Started",
        "pipelines": [{"pipelineReference": ref("PL_Simple", "PipelineReference")},
                      {"pipelineReference": ref("PL_Load_HR", "PipelineReference")}],
        "typeProperties": {"recurrence": {"frequency": "Day", "interval": 1, "startTime": "2024-01-01T02:00:00",
                                          "timeZone": "UTC", "schedule": {"hours": [2], "minutes": [0]}}}}}
    files["trigger/TR_Tumble.json"] = {"name": "TR_Tumble", "properties": {
        "type": "TumblingWindowTrigger", "runtimeState": "Stopped",
        "pipeline": {"pipelineReference": ref("PL_OnPrem", "PipelineReference")},
        "typeProperties": {"frequency": "Hour", "interval": 6, "startTime": "2024-01-01T00:00:00Z", "delay": "00:00:00",
                           "maxConcurrency": 1}}}
    files["trigger/TR_Blob.json"] = {"name": "TR_Blob", "properties": {
        "type": "BlobEventsTrigger", "runtimeState": "Started",
        "pipelines": [{"pipelineReference": ref("PL_Config", "PipelineReference")}],
        "typeProperties": {"blobPathBeginsWith": "/in/blobs/", "blobPathEndsWith": ".csv",
                           "events": ["Microsoft.Storage.BlobCreated"]}}}
    files["dataflow/DF_One.json"] = {"name": "DF_One", "properties": {"type": "MappingDataFlow", "typeProperties": {
        "sources": [{"name": "s"}], "sinks": [{"name": "k"}], "transformations": [{"name": "a"}, {"name": "b"}]}}}
    for rel, obj in files.items():
        p = REPO / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    # Deliberately bad files: one invalid JSON file and one non-JSON file.
    (REPO / "pipeline" / "broken.json").write_text("{ this is not json", encoding="utf-8")
    (REPO / "pipeline" / "notes.txt").write_text("ignore me", encoding="utf-8")

    # Returned metadata for fixture-sql / etl_db. hr_config and src are deliberately missing,
    # so they become TABLE_NOT_FOUND_IN_METADATA; api_password is a sensitive column.
    META.mkdir(parents=True, exist_ok=True)
    pre = "fixture-sql.database.windows.net__etl_db"
    (META / f"{pre}__columns.csv").write_text(
        "TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,ORDINAL_POSITION,DATA_TYPE,CHARACTER_MAXIMUM_LENGTH,NUMERIC_PRECISION,"
        "NUMERIC_SCALE,DATETIME_PRECISION,IS_NULLABLE,COLUMN_DEFAULT,IS_IDENTITY,IDENT_SEED,IDENT_INCR\n"
        "etl,config,id,1,int,,10,0,,NO,,1,1,1\n"
        "etl,config,table_name,2,nvarchar,128,,,,NO,,0,,\n"
        "etl,config,api_password,3,nvarchar,-1,,,,YES,,0,,\n"
        "etl,config,amount,4,decimal,,18,2,,YES,((0)),0,,\n"
        "etl,config,is_active,5,bit,,,,,NO,((1)),0,,\n"
        "dbo,watermark,last_value,1,datetime2,,,,7,YES,,0,,\n", encoding="utf-8")
    (META / f"{pre}__primary_keys.csv").write_text(
        "TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,ORDINAL_POSITION\netl,config,id,1\n", encoding="utf-8")
    (META / f"{pre}__row_counts.csv").write_text(
        "TABLE_SCHEMA,TABLE_NAME,ROW_COUNT\netl,config,3\ndbo,watermark,1\n", encoding="utf-8")
    (META / "etl_db.etl.config.csv").write_text(
        "id,table_name,api_password,amount,is_active\n"
        f"1,customers,{DATA_SECRET},1.00,1\n2,orders,x,2.00,1\n3,items,y,3.00,0\n", encoding="utf-8")


if __name__ == "__main__":
    main()
