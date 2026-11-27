"""Inventory output tests."""
from __future__ import annotations

from conftest import read_csv


def test_row_counts(scan_offline):
    out = scan_offline.output
    assert len(read_csv(out / "pipeline_inventory.csv")) == 11
    assert len(read_csv(out / "activity_inventory.csv")) == 39
    assert len(read_csv(out / "connection_inventory.csv")) == 8
    assert len(read_csv(out / "trigger_inventory.csv")) == 3
    assert len(read_csv(out / "pipeline_fingerprints.csv")) == 11


def test_called_by_and_triggers(scan_offline):
    rows = {r["pipeline_name"]: r for r in read_csv(scan_offline.output / "pipeline_inventory.csv")}
    assert rows["PL_Simple_Low"]["called_by_pipelines"] == "PL_Parent"
    assert rows["PL_Parent"]["calls_pipelines"] == "PL_Simple_Low"
    assert rows["PL_Load_Sales"]["triggers"] == "TR_Daily"
    assert rows["PL_Parent"]["triggers"] == "TR_Daily"
    assert rows["PL_Load_HR"]["triggers"] == "TR_Tumble"
    assert rows["PL_Load_Sales"]["has_trigger"] == "true"
    assert rows["PL_Simple_Low"]["possibly_unused"] == "false"
    assert rows["PL_Medium"]["possibly_unused"] == "true"
    assert rows["PL_Parent"]["uses_dataflow"] == "true"
    assert rows["PL_Load_Sales"]["parameter_names"] == "run_date"
    assert rows["PL_Load_Sales"]["folder"] == "Sales"


def test_activity_rows(scan_offline):
    rows = {(r["pipeline_name"], r["activity_name"]): r for r in read_csv(scan_offline.output / "activity_inventory.csv")}
    send = rows[("PL_Load_Sales", "SendAlert")]
    assert send["depends_on"] == "MergeSales:Failed" and send["dependency_prefix"] == "(onFail)"
    assert send["level"] == "3"
    inner = rows[("PL_Load_Sales", "CopyToStaging")]
    assert (inner["parent_activity"], inner["branch"], inner["nesting_depth"]) == ("LoopTables", "loop", "1")
    assert (inner["source_category"], inner["sink_category"], inner["short_label"]) == ("file", "db", "Copy(file->db)")
    run_child = rows[("PL_Parent", "RunChild")]
    assert (run_child["child_pipeline"], run_child["wait_on_completion"]) == ("PL_Simple_Low", "true")
    loop = rows[("PL_Load_Sales", "LoopTables")]
    assert (loop["is_sequential"], loop["batch_count"], loop["short_label"]) == ("false", "4", "ForEach")


def test_connections_and_triggers(scan_offline):
    conns = {r["linked_service_name"]: r for r in read_csv(scan_offline.output / "connection_inventory.csv")}
    assert conns["LS_SqlOnPrem"]["is_onprem"] == "true" and conns["LS_SqlOnPrem"]["category"] == "db-onprem"
    assert conns["LS_SqlOnPrem"]["integration_runtime_type"] == "SelfHosted"
    assert conns["LS_Rest"]["is_parameterized"] == "true"
    assert conns["LS_KV_Sql"]["uses_key_vault"] == "true"
    assert int(conns["LS_AzSql"]["dataset_count"]) == 2
    trig = {r["trigger_name"]: r for r in read_csv(scan_offline.output / "trigger_inventory.csv")}
    assert trig["TR_Daily"]["schedule_details"] == '{"hours":[2],"minutes":[0]}'
    assert trig["TR_Blob"]["event_details"] == \
        "beginsWith=/landing/blobs/in/;endsWith=.csv;events=Microsoft.Storage.BlobCreated"
    assert (trig["TR_Tumble"]["frequency"], trig["TR_Tumble"]["interval"]) == ("Hour", "6")


def test_complexity_low_medium_high(scan_offline):
    rows = {r["pipeline_name"]: r for r in read_csv(scan_offline.output / "pipeline_inventory.csv")}
    assert (rows["PL_Simple_Low"]["complexity"], rows["PL_Simple_Low"]["complexity_reasons"]) == ("Low", "simple")
    assert (rows["PL_Medium"]["complexity"], rows["PL_Medium"]["complexity_reasons"]) == ("Medium", "has_container")
    assert rows["PL_Load_Sales"]["complexity_reasons"] == "error_handling_path;external_call;has_container"
    assert (rows["PL_High_OnPrem"]["complexity"], rows["PL_High_OnPrem"]["complexity_reasons"]) == \
        ("High", "onprem_source")
    assert rows["PL_Nested"]["complexity_reasons"] == "deep_nesting"
    assert rows["PL_Nested"]["max_nesting_depth"] == "3"
    assert rows["PL_Parent"]["complexity_reasons"] == "complex_activity:ExecuteDataFlow"
    assert rows["PL_Unknown_Type"]["complexity_reasons"] == "complex_activity:FancyNewActivity"


def test_config_overrides_without_code_changes(tmp_path):
    import json

    from adf_discovery_agent.__main__ import CONFIG_DIR, run_scan
    from conftest import REPO
    labels = json.loads((CONFIG_DIR / "labels.json").read_text())
    labels["FancyNewActivity"] = "Fancy"
    cats = json.loads((CONFIG_DIR / "categories.json").read_text())
    cats["file"].remove("AzureBlobStorage")
    cats["blob"] = ["AzureBlobStorage"]
    cx = json.loads((CONFIG_DIR / "complexity.json").read_text())
    cx["medium"]["moderate_activities_min"] = 1
    for name, data in (("l.json", labels), ("c.json", cats), ("x.json", cx)):
        (tmp_path / name).write_text(json.dumps(data))
    res = run_scan(REPO, tmp_path / "o", labels_path=str(tmp_path / "l.json"),
                   categories_path=str(tmp_path / "c.json"), complexity_path=str(tmp_path / "x.json"),
                   formats={"csv"})
    fps = {r["pipeline_name"]: r["fingerprint_text"] for r in read_csv(res.output / "pipeline_fingerprints.csv")}
    assert fps["PL_Unknown_Type"] == "Fancy"
    assert fps["PL_Simple_Low"] == "Copy(blob->db)"
    rows = {r["pipeline_name"]: r for r in read_csv(res.output / "pipeline_inventory.csv")}
    assert rows["PL_Simple_Low"]["complexity"] == "Medium"
    assert rows["PL_Unknown_Type"]["complexity"] == "Medium"
