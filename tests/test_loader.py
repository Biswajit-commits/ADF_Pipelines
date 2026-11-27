"""Loader and parsing tests."""
from __future__ import annotations

import shutil

from adf_discovery_agent.loader import load_estate
from adf_discovery_agent.warnings_log import WarningsLog
from conftest import REPO


def test_all_object_types_load():
    w = WarningsLog()
    e = load_estate(REPO, w)
    assert len(e.pipelines) == 11
    assert len(e.datasets) == 7
    assert len(e.linked_services) == 8
    assert len(e.integration_runtimes) == 2
    assert len(e.triggers) == 3
    assert len(e.dataflows) == 1
    assert e.dataflows["DF_One"].transformation_count == 2


def test_missing_folders_do_not_fail(tmp_path):
    (tmp_path / "pipeline").mkdir()
    shutil.copy(REPO / "pipeline" / "PL_Simple_Low.json", tmp_path / "pipeline")
    w = WarningsLog()
    e = load_estate(tmp_path, w)
    assert list(e.pipelines) == ["PL_Simple_Low"]
    assert not e.datasets and not e.triggers and not e.integration_runtimes


def test_empty_folder_is_fine(tmp_path):
    e = load_estate(tmp_path, WarningsLog())
    assert not e.pipelines


def test_invalid_json_is_warning_not_failure():
    w = WarningsLog()
    e = load_estate(REPO, w)
    assert "PL_Simple_Low" in e.pipelines
    bad = [x for x in w.items if x.object_type == "file" and "broken.json" in x.object_name]
    assert len(bad) == 1 and "Could not parse" in bad[0].message


def test_non_json_ignored():
    w = WarningsLog()
    load_estate(REPO, w)
    assert not any("notes.txt" in x.object_name for x in w.items)


def test_nested_activities_all_container_types():
    e = load_estate(REPO, WarningsLog())
    acts = {a.name: a for a in e.pipelines["PL_Nested"].all_activities()}
    assert acts["EachItem"].nesting_depth == 0
    assert (acts["CheckMode"].parent_activity, acts["CheckMode"].branch, acts["CheckMode"].nesting_depth) == \
        ("EachItem", "loop", 1)
    assert (acts["RouteByType"].branch, acts["RouteByType"].nesting_depth) == ("ifTrue", 2)
    assert (acts["PollUntilDone"].branch, acts["PollUntilDone"].nesting_depth) == ("ifFalse", 2)
    assert (acts["CopyFull"].parent_activity, acts["CopyFull"].branch, acts["CopyFull"].nesting_depth) == \
        ("RouteByType", "case:full", 3)
    assert acts["WaitDelta"].branch == "case:delta"
    assert (acts["SetDefault"].branch, acts["SetDefault"].nesting_depth) == ("default", 3)
    assert (acts["PollWait"].parent_activity, acts["PollWait"].branch, acts["PollWait"].nesting_depth) == \
        ("PollUntilDone", "loop", 3)
    assert acts["RouteByType"].case_count == 2
    assert acts["EachItem"].is_sequential is False and acts["EachItem"].batch_count == 4
