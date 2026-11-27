"""Builds the hand-made ADF fixture repository used by the tests.

Run once (python tests/fixtures/make_fixtures.py) to regenerate tests/fixtures/repo and
tests/fixtures/metadata. The generated JSON files are checked in; tests read them directly.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE / "repo"
META = HERE / "metadata"

FIXTURE_PASSWORD = "FixtureP@ssw0rd!"
FIXTURE_USER = "fixture_user"
FIXTURE_DATA_VALUE = "SECRET_DATA_VALUE_123"


def ref(name: str, kind: str = "DatasetReference") -> dict:
    return {"referenceName": name, "type": kind}


def dep(activity: str, *conds: str) -> dict:
    return {"activity": activity, "dependencyConditions": list(conds or ["Succeeded"])}


def act(name: str, atype: str, depends: list | None = None, **extra) -> dict:
    a = {"name": name, "type": atype, "dependsOn": depends or [],
         "policy": {"timeout": "0.12:00:00", "retry": 0}, "typeProperties": extra.pop("tp", {})}
    a.update(extra)
    return a


def copy(name: str, src: str, sink: str, depends: list | None = None) -> dict:
    return act(name, "Copy", depends, inputs=[ref(src)], outputs=[ref(sink)],
               tp={"source": {"type": "DelimitedTextSource"}, "sink": {"type": "AzureSqlSink"}})


def lookup(name: str, dataset: str, query: str | None = None, first_row_only: bool | None = None,
           depends: list | None = None, **source) -> dict:
    src = {"type": "AzureSqlSource", **source}
    if query is not None:
        src["sqlReaderQuery"] = query
    tp = {"source": src, "dataset": ref(dataset)}
    if first_row_only is not None:
        tp["firstRowOnly"] = first_row_only
    return act(name, "Lookup", depends, tp=tp)


def foreach(name: str, items_from: str, inner: list, sequential: bool = False, depends: list | None = None) -> dict:
    return act(name, "ForEach", depends, tp={
        "items": {"value": f"@activity('{items_from}').output.value", "type": "Expression"},
        "isSequential": sequential, "batchCount": 4, "activities": inner})


def proc(name: str, ls: str, proc_name: str, depends: list | None = None) -> dict:
    return act(name, "SqlServerStoredProcedure", depends, linkedServiceName=ref(ls, "LinkedServiceReference"),
               tp={"storedProcedureName": proc_name})


def web(name: str, depends: list | None = None) -> dict:
    return act(name, "WebActivity", depends, tp={"url": "https://example.invalid/alert", "method": "POST"})


def pipeline(name: str, activities: list, params: dict | None = None, folder: str | None = None) -> dict:
    p = {"activities": activities, "parameters": params or {}, "variables": {}}
    if folder:
        p["folder"] = {"name": folder}
    return {"name": name, "properties": p}


def load_sales() -> dict:
    return pipeline("PL_Load_Sales", [
        lookup("GetTableList", "DS_Sql_Generic", "SELECT table_name FROM etl.sales_tables", False),
        foreach("LoopTables", "GetTableList", [copy("CopyToStaging", "DS_Blob_File", "DS_Sql_Table")],
                depends=[dep("GetTableList")]),
        proc("MergeSales", "LS_AzSql", "etl.usp_merge_sales", [dep("LoopTables")]),
        proc("LogSuccess", "LS_AzSql", "etl.usp_log_success", [dep("MergeSales")]),
        web("SendAlert", [dep("MergeSales", "Failed")]),
    ], {"run_date": {"type": "String", "defaultValue": "2024-01-01"}}, folder="Sales")


def load_hr() -> dict:
    return pipeline("PL_Load_HR", [
        web("NotifyFailure", [dep("UpsertEmployees", "Failed")]),
        proc("UpsertEmployees", "LS_AzSql", "hr.usp_upsert_employees", [dep("ForEachFile")]),
        foreach("ForEachFile", "ListHrFiles", [copy("CopyHrFile", "DS_ADLS_File", "DS_Sql_Table")],
                depends=[dep("ListHrFiles")]),
        lookup("ListHrFiles", "DS_Sql_Generic", "SELECT file_name FROM hr.file_list WHERE active = 1", False),
        proc("WriteAudit", "LS_AzSql", "hr.usp_audit", [dep("UpsertEmployees")]),
    ], {"region": {"type": "String", "defaultValue": "EU"}}, folder="HR")


def nested() -> dict:
    switch = act("RouteByType", "Switch", tp={
        "on": {"value": "@item().type", "type": "Expression"},
        "cases": [
            {"value": "full", "activities": [copy("CopyFull", "DS_Blob_File", "DS_Sql_Table")]},
            {"value": "delta", "activities": [act("WaitDelta", "Wait", tp={"waitTimeInSeconds": 1})]},
        ],
        "defaultActivities": [act("SetDefault", "SetVariable", tp={"variableName": "v", "value": "x"})]})
    until = act("PollUntilDone", "Until", tp={"expression": {"value": "@equals(1,1)", "type": "Expression"},
                                             "activities": [act("PollWait", "Wait", tp={"waitTimeInSeconds": 5})]})
    if_cond = act("CheckMode", "IfCondition", tp={
        "expression": {"value": "@equals(item().mode,'x')", "type": "Expression"},
        "ifTrueActivities": [switch], "ifFalseActivities": [until]})
    return pipeline("PL_Nested", [
        lookup("GetItems", "DS_Sql_Generic", "SELECT * FROM etl.items", False),
        foreach("EachItem", "GetItems", [if_cond], depends=[dep("GetItems")]),
    ])


def config_pipeline() -> dict:
    return pipeline("PL_Config", [
        lookup("GetConfig", "DS_Sql_Generic",
               "WITH recent AS (SELECT * FROM etl.load_log) SELECT c.* FROM etl.config c "
               "JOIN [etl].[watermark] w ON w.id = c.id JOIN recent r ON r.id = c.id", False),
        foreach("RunEach", "GetConfig", [copy("CopyEach", "DS_Blob_File", "DS_Sql_Table")],
                depends=[dep("GetConfig")]),
        lookup("GetOnPremWatermark", "DS_OnPrem_Table"),
        lookup("GetByProc", "DS_Sql_Generic", sqlReaderStoredProcedureName="etl.usp_get_config"),
        lookup("GetByExpression", "DS_Sql_Generic",
               {"value": "@concat('SELECT * FROM ', pipeline().parameters.t)", "type": "Expression"}),
        lookup("GetQuoted", "DS_Sql_Generic", "SELECT * FROM [etl].[o'brien]", True),
    ])


PIPELINES = {
    "PL_Load_Sales": load_sales(),
    "PL_Load_HR": load_hr(),
    "PL_Simple_Low": pipeline("PL_Simple_Low", [copy("CopyOne", "DS_Blob_File", "DS_Sql_Table")]),
    "PL_Medium": pipeline("PL_Medium", [
        lookup("GetCount", "DS_Sql_Generic", "SELECT COUNT(*) AS n FROM dbo.orders", True),
        act("IfAny", "IfCondition", [dep("GetCount")], tp={
            "expression": {"value": "@greater(1,0)", "type": "Expression"},
            "ifTrueActivities": [copy("CopyOrders", "DS_Blob_File", "DS_Sql_Table")], "ifFalseActivities": []}),
    ]),
    "PL_High_OnPrem": pipeline("PL_High_OnPrem", [copy("CopyFromOnPrem", "DS_OnPrem_Table", "DS_Blob_File")]),
    "PL_Nested": nested(),
    "PL_Parent": pipeline("PL_Parent", [
        act("RunChild", "ExecutePipeline", tp={"pipeline": ref("PL_Simple_Low", "PipelineReference"),
                                              "waitOnCompletion": True}),
        act("RunDataFlow", "ExecuteDataFlow", [dep("RunChild")],
            tp={"dataflow": ref("DF_One", "DataFlowReference")}),
    ]),
    "PL_Config": config_pipeline(),
    "PL_MissingRefs": pipeline("PL_MissingRefs", [
        act("CopyMissing", "Copy", inputs=[ref("DS_DoesNotExist")],
            outputs=[{"referenceName": {"value": "@pipeline().parameters.ds", "type": "Expression"},
                      "type": "DatasetReference"}]),
        copy("CopyBadDep", "DS_MissingLS", "DS_Blob_File", [dep("NoSuchActivity")]),
    ]),
    "PL_Unknown_Type": pipeline("PL_Unknown_Type", [act("Fancy", "FancyNewActivity")]),
    "PL_XSS": pipeline("PL_<script>alert(1)</script>", [act("Wait1", "Wait")]),
}

LINKED_SERVICES = {
    "LS_Blob": {"type": "AzureBlobStorage", "typeProperties": {"connectionString": "DefaultEndpointsProtocol=https;"
                                                                                  "AccountName=fixture;AccountKey=abc"}},
    "LS_ADLS": {"type": "AzureBlobFS", "typeProperties": {"url": "https://fixture.dfs.core.windows.net"}},
    "LS_AzSql": {"type": "AzureSqlDatabase", "typeProperties": {
        "server": "fixture-sql.database.windows.net", "database": "etl_db", "userName": FIXTURE_USER,
        "password": {"type": "SecureString", "value": FIXTURE_PASSWORD}}},
    "LS_SqlOnPrem": {"type": "SqlServer", "connectVia": ref("IR_SelfHosted", "IntegrationRuntimeReference"),
                     "typeProperties": {"connectionString": f"Data Source=onprem-sql01;Initial Catalog=etl_control;"
                                                            f"User ID={FIXTURE_USER};Password={FIXTURE_PASSWORD}"}},
    "LS_KV_Sql": {"type": "AzureSqlDatabase", "typeProperties": {"connectionString": {
        "type": "AzureKeyVaultSecret", "store": ref("LS_KV", "LinkedServiceReference"), "secretName": "sql-cs"}}},
    "LS_Weird": {"type": "MadeUpStore", "typeProperties": {}},
    "LS_MissingIR": {"type": "Sftp", "connectVia": ref("IR_Missing", "IntegrationRuntimeReference"),
                     "typeProperties": {"host": "sftp.example.invalid"}},
    "LS_Rest": {"type": "RestService", "parameters": {"base": {"type": "String"}},
                "typeProperties": {"url": "@{linkedService().base}"}},
}

DATASETS = {
    "DS_Blob_File": ("DelimitedText", "LS_Blob", {"location": {"type": "AzureBlobStorageLocation"}}),
    "DS_ADLS_File": ("DelimitedText", "LS_ADLS", {"location": {"type": "AzureBlobFSLocation"}}),
    "DS_Sql_Table": ("AzureSqlTable", "LS_AzSql", {"schema": "stg", "table": "sales"}),
    "DS_Sql_Generic": ("AzureSqlTable", "LS_AzSql", {}),
    "DS_OnPrem_Table": ("SqlServerTable", "LS_SqlOnPrem", {"schema": "etl", "table": "watermark"}),
    "DS_MissingLS": ("DelimitedText", "LS_DoesNotExist", {}),
    "DS_KV": ("AzureSqlTable", "LS_KV_Sql", {"tableName": "etl.kv_table"}),
}

TRIGGERS = {
    "TR_Daily": {"type": "ScheduleTrigger", "runtimeState": "Started",
                 "pipelines": [{"pipelineReference": ref("PL_Load_Sales", "PipelineReference")},
                               {"pipelineReference": ref("PL_Parent", "PipelineReference")}],
                 "typeProperties": {"recurrence": {"frequency": "Day", "interval": 1,
                                                   "startTime": "2024-01-01T02:00:00Z", "timeZone": "UTC",
                                                   "schedule": {"hours": [2], "minutes": [0]}}}},
    "TR_Blob": {"type": "BlobEventsTrigger", "runtimeState": "Stopped",
                "pipelines": [{"pipelineReference": ref("PL_Config", "PipelineReference")}],
                "typeProperties": {"blobPathBeginsWith": "/landing/blobs/in/", "blobPathEndsWith": ".csv",
                                   "events": ["Microsoft.Storage.BlobCreated"]}},
    "TR_Tumble": {"type": "TumblingWindowTrigger", "runtimeState": "Started",
                  "pipeline": {"pipelineReference": ref("PL_Load_HR", "PipelineReference")},
                  "typeProperties": {"frequency": "Hour", "interval": 6, "startTime": "2024-01-01T00:00:00Z",
                                     "delay": "00:10:00", "maxConcurrency": 2}},
}


def write(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def main() -> None:
    for d in (REPO, META):
        if d.exists():
            shutil.rmtree(d)
    for fname, data in PIPELINES.items():
        write(REPO / "pipeline" / f"{fname}.json", data)
    (REPO / "pipeline" / "broken.json").write_text("{ this is not valid json", encoding="utf-8")
    (REPO / "pipeline" / "notes.txt").write_text("not a JSON file; must be ignored", encoding="utf-8")
    for name, props in LINKED_SERVICES.items():
        write(REPO / "linkedService" / f"{name}.json", {"name": name, "properties": props})
    for name, (dtype, ls, tp) in DATASETS.items():
        write(REPO / "dataset" / f"{name}.json", {"name": name, "properties": {
            "type": dtype, "linkedServiceName": ref(ls, "LinkedServiceReference"), "typeProperties": tp}})
    for name, ttype in (("IR_SelfHosted", "SelfHosted"), ("IR_Managed", "Managed")):
        write(REPO / "integrationRuntime" / f"{name}.json", {"name": name, "properties": {"type": ttype}})
    for name, props in TRIGGERS.items():
        write(REPO / "trigger" / f"{name}.json", {"name": name, "properties": props})
    write(REPO / "dataflow" / "DF_One.json", {"name": "DF_One", "properties": {
        "type": "MappingDataFlow", "typeProperties": {"sources": [{"name": "src"}], "sinks": [{"name": "snk"}],
                                                      "transformations": [{"name": "t1"}, {"name": "t2"}]}}})

    # Metadata returned by the "DBA" for fixture-sql / etl_db (etl.watermark intentionally missing).
    META.mkdir(parents=True)
    p = "fixture-sql.database.windows.net__etl_db"
    cols = ("TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,ORDINAL_POSITION,DATA_TYPE,CHARACTER_MAXIMUM_LENGTH,"
            "NUMERIC_PRECISION,NUMERIC_SCALE,DATETIME_PRECISION,IS_NULLABLE,COLUMN_DEFAULT,IS_IDENTITY,"
            "IDENT_SEED,IDENT_INCR\n"
            "etl,config,id,1,int,,10,0,,NO,,1,1,1\n"
            "etl,config,table_name,2,nvarchar,-1,,,,NO,,0,,\n"
            "etl,config,api_token,3,varchar,100,,,,YES,,0,,\n"
            "etl,config,load_flag,4,bit,,,,,NO,((1)),0,,\n"
            "etl,config,amount,5,decimal,,18,2,,YES,,0,,\n"
            "etl,config,updated_at,6,datetime2,,,,7,YES,(sysutcdatetime()),0,,\n")
    (META / f"{p}__columns.csv").write_text(cols, encoding="utf-8")
    (META / f"{p}__primary_keys.csv").write_text(
        "TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,ORDINAL_POSITION\netl,config,id,1\n", encoding="utf-8")
    (META / f"{p}__row_counts.csv").write_text(
        "TABLE_SCHEMA,TABLE_NAME,ROW_COUNT\netl,config,10\n", encoding="utf-8")
    (META / "etl_db.etl.config.csv").write_text(
        "id,table_name,api_token,load_flag\n1,sales," + FIXTURE_DATA_VALUE + ",1\n2,hr,tok2,1\n", encoding="utf-8")


if __name__ == "__main__":
    main()
