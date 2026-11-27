"""Fingerprint invariance, sensitivity and the Section 9 worked example."""
from __future__ import annotations

import json
from pathlib import Path

from adf_discovery_agent.__main__ import _load_json
from adf_discovery_agent.fingerprint import build_fingerprints, fingerprint_id
from adf_discovery_agent.loader import load_estate
from adf_discovery_agent.resolver import Resolver
from adf_discovery_agent.warnings_log import WarningsLog
from conftest import REPO, read_csv

WORKED = "Lookup(db) > ForEach[Copy(file->db)] > StoredProc > (onFail)Web + StoredProc"


def fingerprints(repo: Path) -> dict[str, tuple[str, str]]:
    w = WarningsLog()
    e = load_estate(repo, w)
    Resolver(e, _load_json(None, "categories.json"), w).resolve_all()
    return build_fingerprints(e, _load_json(None, "labels.json"), w).by_pipeline


def edit(repo: Path, name: str, fn) -> None:
    p = repo / "pipeline" / f"{name}.json"
    d = json.loads(p.read_text())
    fn(d)
    p.write_text(json.dumps(d))


def acts(d: dict) -> list[dict]:
    return d["properties"]["activities"]


# ---------------------------------------------------------------- worked example
def test_worked_example_text_and_shared_id():
    fp = fingerprints(REPO)
    assert fp["PL_Load_Sales"][1] == WORKED
    assert fp["PL_Load_HR"][1] == WORKED
    assert fp["PL_Load_Sales"][0] == fp["PL_Load_HR"][0] == fingerprint_id(WORKED)
    assert len(fp["PL_Load_Sales"][0]) == 10


def test_worked_example_levels(scan_offline):
    rows = {r["activity_name"]: r["level"] for r in read_csv(scan_offline.output / "activity_inventory.csv")
            if r["pipeline_name"] == "PL_Load_Sales" and r["parent_activity"] == ""}
    assert rows == {"GetTableList": "0", "LoopTables": "1", "MergeSales": "2", "LogSuccess": "3", "SendAlert": "3"}


def test_worked_example_single_pattern(scan_offline):
    pats = read_csv(scan_offline.output / "pattern_candidates.csv")
    row = [p for p in pats if p["fingerprint_text"] == WORKED][0]
    assert row["pipeline_count"] == "2" and row["example_pipelines"] == "PL_Load_HR;PL_Load_Sales"
    assert pats[0]["rank"] == "1" and pats[0]["fingerprint_text"] == WORKED


def test_fingerprint_text_is_ascii():
    for _, text in fingerprints(REPO).values():
        assert text.isascii()


# ---------------------------------------------------------------- invariance
def test_rename_activities_invariant(repo_copy):
    before = fingerprints(repo_copy)["PL_Load_Sales"]

    def rename(d):
        mapping = {a["name"]: f"X_{i}" for i, a in enumerate(acts(d))}
        mapping["CopyToStaging"] = "Renamed_Inner"
        text = json.dumps(d)
        for old, new in mapping.items():
            text = text.replace(f'"{old}"', f'"{new}"').replace(f"'{old}'", f"'{new}'")
        d.clear()
        d.update(json.loads(text))
    edit(repo_copy, "PL_Load_Sales", rename)
    assert fingerprints(repo_copy)["PL_Load_Sales"] == before


def test_table_proc_param_values_invariant(repo_copy):
    before = fingerprints(repo_copy)["PL_Load_Sales"]

    def change(d):
        a = acts(d)
        a[0]["typeProperties"]["source"]["sqlReaderQuery"] = "SELECT x FROM other.tbl"
        a[2]["typeProperties"]["storedProcedureName"] = "zzz.other_proc"
        d["properties"]["parameters"]["run_date"]["defaultValue"] = "1999-12-31"
    edit(repo_copy, "PL_Load_Sales", change)
    assert fingerprints(repo_copy)["PL_Load_Sales"] == before


def test_reorder_activities_invariant(repo_copy):
    before = fingerprints(repo_copy)["PL_Load_Sales"]
    edit(repo_copy, "PL_Load_Sales", lambda d: d["properties"].update(activities=list(reversed(acts(d)))))
    assert fingerprints(repo_copy)["PL_Load_Sales"] == before


def test_reorder_switch_cases_invariant(repo_copy):
    before = fingerprints(repo_copy)["PL_Nested"]

    def swap(d):
        sw = acts(d)[1]["typeProperties"]["activities"][0]["typeProperties"]["ifTrueActivities"][0]
        sw["typeProperties"]["cases"].reverse()
    edit(repo_copy, "PL_Nested", swap)
    assert fingerprints(repo_copy)["PL_Nested"] == before


# ---------------------------------------------------------------- sensitivity
def test_adding_activity_changes(repo_copy):
    before = fingerprints(repo_copy)["PL_Simple_Low"]
    edit(repo_copy, "PL_Simple_Low", lambda d: acts(d).append({"name": "W", "type": "Wait", "dependsOn": []}))
    assert fingerprints(repo_copy)["PL_Simple_Low"] != before


def test_sink_db_to_file_changes(repo_copy):
    before = fingerprints(repo_copy)["PL_Simple_Low"]
    edit(repo_copy, "PL_Simple_Low",
         lambda d: acts(d)[0]["outputs"][0].update(referenceName="DS_ADLS_File"))
    after = fingerprints(repo_copy)["PL_Simple_Low"]
    assert after != before and after[1] == "Copy(file->file)"


def test_condition_succeeded_to_failed_changes(repo_copy):
    before = fingerprints(repo_copy)["PL_Load_Sales"]
    edit(repo_copy, "PL_Load_Sales", lambda d: acts(d)[3]["dependsOn"][0].update(dependencyConditions=["Failed"]))
    after = fingerprints(repo_copy)["PL_Load_Sales"]
    assert after != before and "(onFail)StoredProc" in after[1]


def test_foreach_sequential_changes(repo_copy):
    before = fingerprints(repo_copy)["PL_Load_Sales"]
    edit(repo_copy, "PL_Load_Sales", lambda d: acts(d)[1]["typeProperties"].update(isSequential=True))
    after = fingerprints(repo_copy)["PL_Load_Sales"]
    assert after != before and "ForEachSeq[" in after[1]


# ---------------------------------------------------------------- edge cases
def test_cycle_and_empty(repo_copy, tmp_path):
    def cyc(d):
        a = acts(d)
        a[0]["dependsOn"] = [{"activity": a[1]["name"], "dependencyConditions": ["Succeeded"]}]
    edit(repo_copy, "PL_Load_Sales", cyc)
    edit(repo_copy, "PL_Simple_Low", lambda d: d["properties"].update(activities=[]))
    fp = fingerprints(repo_copy)
    assert fp["PL_Simple_Low"][1] == "EMPTY"
    assert fp["PL_Load_Sales"][1]  # still produced despite the cycle


def test_container_formats():
    fp = fingerprints(REPO)
    assert fp["PL_Nested"][1] == ("Lookup(db) > ForEach[If[T: Switch[Copy(file->db) | Wait || default: SetVar] "
                                  "| F: Until[Wait]]]")
    assert fp["PL_Medium"][1] == "Lookup(db) > If[T: Copy(file->db) | F: ]"
    assert fp["PL_Unknown_Type"][1] == "Other(FancyNewActivity)"
