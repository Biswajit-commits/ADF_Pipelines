"""Inventory tests.

Covers spec Section 10 "Inventory" plus the complexity rating: CSV row counts, nested
activity placement, inactive activities, source and sink categories, call and trigger
relationships, and one Low, Medium and High pipeline with their expected reasons.
"""

from __future__ import annotations

from conftest import read_csv


def _by(rows, key):
    """Index a list of CSV rows by the value of one column."""
    return {r[key]: r for r in rows}


def test_row_counts_match_fixture(scan) -> None:
    """Each inventory CSV has one row per fixture object (activities include nested ones)."""
    out = scan["out"]
    assert len(read_csv(out / "pipeline_inventory.csv")) == 10
    assert len(read_csv(out / "connection_inventory.csv")) == 7
    assert len(read_csv(out / "trigger_inventory.csv")) == 3
    acts = read_csv(out / "activity_inventory.csv")
    assert len(acts) == len(scan["data"]["activities"])
    assert sum(1 for a in acts if a["pipeline_name"] == "PL_Nested") == 9


def test_nested_rows_have_parent_branch_depth(scan) -> None:
    """Nested activities appear in activity_inventory.csv with parent, branch, depth and short label."""
    acts = {a["activity_name"]: a for a in read_csv(scan["out"] / "activity_inventory.csv")
            if a["pipeline_name"] == "PL_Nested"}
    assert (acts["Pause"]["parent_activity"], acts["Pause"]["branch"], acts["Pause"]["nesting_depth"]) == \
        ("Repeat", "loop", "3")
    assert acts["CaseCopy"]["branch"] == "case:A"
    assert acts["Outer"]["short_label"] == "ForEachSeq"
    assert acts["Cond"]["short_label"] == "If"


def test_inactive_state(scan) -> None:
    """Inactive activities record state and on_inactive_mark_as (default Succeeded); active ones leave it empty."""
    acts = {a["activity_name"]: a for a in read_csv(scan["out"] / "activity_inventory.csv")}
    assert (acts["SetIt"]["state"], acts["SetIt"]["on_inactive_mark_as"]) == ("Inactive", "Succeeded")
    assert (acts["Boom"]["state"], acts["Boom"]["on_inactive_mark_as"]) == ("Inactive", "Skipped")
    assert (acts["Pause"]["state"], acts["Pause"]["on_inactive_mark_as"]) == ("Active", "")


def test_source_and_sink_categories(scan) -> None:
    """source_category is filled from datasets or direct linked services; sink_category only for Copy."""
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
    """Call relationships, triggers, on-prem flags and trigger and connection details are filled correctly."""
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
    """Fixture pipelines get the expected rating and reasons (reasons are sorted in the CSV)."""
    pls = _by(read_csv(scan["out"] / "pipeline_inventory.csv"), "pipeline_name")
    assert (pls["PL_Simple"]["complexity"], pls["PL_Simple"]["complexity_reasons"]) == ("Low", "simple")
    assert pls["PL_Load_Sales"]["complexity"] == "Medium"
    assert pls["PL_Load_Sales"]["complexity_reasons"] == "error_handling_path;external_call;has_container"
    assert pls["PL_Parent"]["complexity_reasons"] == "calls_children"
    assert pls["PL_OnPrem"]["complexity"] == "High"
    assert pls["PL_OnPrem"]["complexity_reasons"] == "complex_activity:ExecuteDataFlow;onprem_source"
    assert pls["PL_Nested"]["complexity_reasons"] == "deep_nesting"
    assert "complex_activity:FancyNewActivity" in pls["PL_<script>alert(1)</script>"]["complexity_reasons"]
