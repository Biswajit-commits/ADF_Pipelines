"""Loader and parsing tests.

Covers spec Section 10 "Loader and parsing": every object type loads, missing folders and
bad files do not stop the scan, and nested activities are found at every depth for each
container type.
"""

from __future__ import annotations

from conftest import REPO

from adf_discovery_agent.loader import iter_activities, load_repo
from adf_discovery_agent.warnings_log import WarningsLog


def test_all_object_types_load() -> None:
    """Every object folder in the fixture repository is loaded with the expected counts."""
    w = WarningsLog()
    repo = load_repo(REPO, w)
    assert len(repo.pipelines) == 10
    assert len(repo.datasets) == 9
    assert len(repo.linked_services) == 7
    assert len(repo.integration_runtimes) == 2
    assert len(repo.triggers) == 3
    assert len(repo.dataflows) == 1
    assert repo.dataflows["DF_One"].transformation_count == 2


def test_missing_folders_do_not_fail(tmp_path) -> None:
    """A repository with missing folders loads as zero objects instead of failing."""
    (tmp_path / "pipeline").mkdir()
    repo = load_repo(tmp_path, WarningsLog())
    assert repo.pipelines == {} and repo.triggers == {}


def test_invalid_json_is_warning_and_scan_continues() -> None:
    """An invalid JSON file becomes a warning; other files still load and non-JSON files are ignored."""
    w = WarningsLog()
    repo = load_repo(REPO, w)
    assert any(r["object_type"] == "file" and "broken.json" in r["object_name"] for r in w.rows)
    assert "PL_Load_Sales" in repo.pipelines  # other files still loaded
    assert not any("notes.txt" in r["object_name"] for r in w.rows)  # non-JSON ignored


def test_nested_activities_all_container_kinds() -> None:
    """Nested activities keep the correct parent, branch and depth for ForEach, If, Until and Switch."""
    repo = load_repo(REPO, WarningsLog())
    acts = {a.name: a for a in iter_activities(repo.pipelines["PL_Nested"].activities)}
    assert (acts["Cond"].parent, acts["Cond"].branch, acts["Cond"].nesting_depth) == ("Outer", "loop", 1)
    assert (acts["Repeat"].parent, acts["Repeat"].branch, acts["Repeat"].nesting_depth) == ("Cond", "ifTrue", 2)
    assert (acts["Pause"].parent, acts["Pause"].branch, acts["Pause"].nesting_depth) == ("Repeat", "loop", 3)
    assert (acts["SetIt"].parent, acts["SetIt"].branch) == ("Cond", "ifFalse")
    assert (acts["CaseCopy"].parent, acts["CaseCopy"].branch) == ("Route", "case:A")
    assert acts["CaseWait"].branch == "case:B"
    assert (acts["Boom"].parent, acts["Boom"].branch) == ("Route", "default")
    assert acts["Outer"].is_sequential is True and acts["Outer"].batch_count == 4
    assert acts["Route"].case_count == 2
