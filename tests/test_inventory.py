"""Inventory tests."""

from __future__ import annotations

from conftest import read_csv


def _by(rows, key):
    return {r[key]: r for r in rows}


def test_row_counts_match_fixture(scan) -> None:
    out = scan["out"]
    assert len(read_csv(out / "pipeline_inventory.csv")) == 10
    assert len(read_csv(out / "connection_inventory.csv")) == 7
    assert len(read_csv(out / "trigger_inventory.csv")) == 3
    acts = read_csv(out / "activity_inventory.csv")
    assert len(acts) == len(scan["data"]["activities"])
    assert sum(1 for a in acts if a["pipeline_name"] == "PL_Nested") == 9


def test_nested_rows_have_parent_branch_depth(scan) -> None:
    acts = {a["activity_name"]: a for a in read_csv(scan["out"] / "activity_inventory.csv")
            if a["pipeline_name"] == "PL_Nested"}
    assert (acts["Pause"]["parent_activity"], acts["Pause"]["branch"], acts["Pause"]["nesting_depth"]) == \
        ("Repeat", "loop", "3")
    assert acts["CaseCopy"]["branch"] == "case:A"
    assert acts["Outer"]["short_label"] == "ForEachSeq"
    assert acts["Cond"]["short_label"] == "If"


def test_inactive_state(scan) -> None:
    acts = {a["activity_name"]: a for a in read_csv(scan["out"] / "activity_inventory.csv")}
    assert (acts["SetIt"]["state"], acts["SetIt"]["on_inactive_mark_as"]) == ("Inactive", "Succeeded")
    assert (acts["Boom"]["state"], acts["Boom"]["on_inactive_mark_as"]) == ("Inactive", "Skipped")
    assert (acts["Pause"]["state"], acts["Pause"]["on_inactive_mark_as"]) == ("Active", "")


def test_source_and_sink_categories(scan) -> None:
    acts = {a["activity_name"]: a for a in read_csv(scan["out"] / "activity_inventory.csv")}
    assert (acts["CopyToStaging"]["source_category"], acts["CopyToStaging"]["sink_category"]) == ("file", "db")
    for name in ("GetTableList", "LkpTable"):
        assert acts[name]["source_category"] == "db" and acts[name]["sink_category"] == ""
    for name in ("Meta", "Remove", "Check"):
        assert acts[name]["source_category"] == "file" and acts[name]["sink_category"] == ""
    for name in ("MergeSales", "RunScript"):
        assert acts[name]["source_category"] == "db" and acts[name]["sink_category"] == ""
    assert acts["SendAlert"]["dependency_prefix"] == "(onFail)"
    assert acts["SendAlert"]["depends_on"] == "MergeSales:Failed"


def test_called_by_and_triggers(scan) -> None:
    pls = _by(read_csv(scan["out"] / "pipeline_inventory.csv"), "pipeline_name")
    assert pls["PL_Load_Sales"]["called_by_pipelines"] == "PL_Parent"
    assert pls["PL_Parent"]["calls_pipelines"] == "PL_Ghost;PL_Load_Sales"
    assert pls["PL_Load_HR"]["triggers"] == "TR_Daily"
    assert pls["PL_Load_HR"]["has_trigger"] == "true"
    assert pls["PL_Parent"]["possibly_unused"] == "true"
    assert pls["PL_Load_Sales"]["possibly_unused"] == "false"
    assert pls["PL_OnPrem"]["uses_onprem"] == "true" and pls["PL_OnPrem"]["uses_dataflow"] == "true"
    assert pls["PL_Nested"]["max_nesting_depth"] == "3"
    trig = _by(read_csv(scan["out"] / "trigger_inventory.csv"), "trigger_name")
    assert trig["TR_Daily"]["schedule_details"] == '{"hours":[2],"minutes":[0]}'
    assert trig["TR_Tumble"]["frequency"] == "Hour"
    assert trig["TR_Blob"]["event_details"] == "beginsWith=/in/blobs/;endsWith=.csv;events=Microsoft.Storage.BlobCreated"
    conns = _by(read_csv(scan["out"] / "connection_inventory.csv"), "linked_service_name")
    assert conns["LS_OnPrem_Sql"]["uses_key_vault"] == "true" and conns["LS_OnPrem_Sql"]["is_onprem"] == "true"
    assert conns["LS_Rest"]["integration_runtime_type"] == "Unknown"
    assert conns["LS_Rest"]["is_parameterized"] == "true"


def test_complexity_low_medium_high(scan) -> None:
    pls = _by(read_csv(scan["out"] / "pipeline_inventory.csv"), "pipeline_name")
    assert (pls["PL_Simple"]["complexity"], pls["PL_Simple"]["complexity_reasons"]) == ("Low", "simple")
    assert pls["PL_Load_Sales"]["complexity"] == "Medium"
    assert pls["PL_Load_Sales"]["complexity_reasons"] == "error_handling_path;external_call;has_container"
    assert pls["PL_Parent"]["complexity_reasons"] == "calls_children"
    assert pls["PL_OnPrem"]["complexity"] == "High"
    assert pls["PL_OnPrem"]["complexity_reasons"] == "complex_activity:ExecuteDataFlow;onprem_source"
    assert pls["PL_Nested"]["complexity_reasons"] == "deep_nesting"
    assert "complex_activity:FancyNewActivity" in pls["PL_<script>alert(1)</script>"]["complexity_reasons"]
