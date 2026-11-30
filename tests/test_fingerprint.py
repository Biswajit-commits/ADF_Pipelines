"""Fingerprint invariance, sensitivity and worked example tests (Sections 8 and 9)."""

from __future__ import annotations

import json

from conftest import fingerprint_of, pipeline_json, read_csv

EXPECTED = "Lookup(db) > ForEach[Copy(file->db)] > StoredProc > (onFail)Web + StoredProc"


def _rename_all(acts: list, suffix: str = "_X") -> None:
    """Rename every activity (and its dependency references) recursively."""
    for a in acts:
        a["name"] += suffix
        for d in a.get("dependsOn", []):
            d["activity"] += suffix
        tp = a.get("typeProperties", {})
        items = tp.get("items")
        if isinstance(items, dict):
            items["value"] = items["value"].replace("')", suffix + "')")
        for key in ("activities", "ifTrueActivities", "ifFalseActivities", "defaultActivities"):
            _rename_all(tp.get(key, []), suffix)
        for c in tp.get("cases", []):
            _rename_all(c["activities"], suffix)


def test_worked_example_text_and_shared_id() -> None:
    sid, stext = fingerprint_of(pipeline_json("PL_Load_Sales"))
    hid, htext = fingerprint_of(pipeline_json("PL_Load_HR"))
    assert stext == EXPECTED
    assert htext == EXPECTED and hid == sid and len(sid) == 10


def test_worked_example_levels(scan) -> None:
    acts = {a["activity_name"]: a["level"] for a in read_csv(scan["out"] / "activity_inventory.csv")
            if a["pipeline_name"] == "PL_Load_Sales"}
    assert acts == {"GetTableList": "0", "LoopTables": "1", "CopyToStaging": "0", "MergeSales": "2",
                    "LogSuccess": "3", "SendAlert": "3"}


def test_worked_example_in_output(scan) -> None:
    fps = {r["pipeline_name"]: r for r in read_csv(scan["out"] / "pipeline_fingerprints.csv")}
    assert fps["PL_Load_Sales"]["fingerprint_text"] == EXPECTED
    assert fps["PL_Load_Sales"]["fingerprint_id"] == fps["PL_Load_HR"]["fingerprint_id"]
    pats = read_csv(scan["out"] / "pattern_candidates.csv")
    assert pats[0]["fingerprint_text"] == EXPECTED and pats[0]["pipeline_count"] == "2"
    assert fps["PL_Empty"]["fingerprint_text"] == "EMPTY"


# Invariance
def test_renaming_activities_keeps_fingerprint() -> None:
    for name in ("PL_Load_Sales", "PL_Nested"):
        p = pipeline_json(name)
        base = fingerprint_of(p)
        _rename_all(p["properties"]["activities"])
        assert fingerprint_of(p) == base


def test_changing_names_and_values_keeps_fingerprint() -> None:
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    acts = p["properties"]["activities"]
    acts[0]["typeProperties"]["source"]["sqlReaderQuery"] = "SELECT * FROM other.tbl"
    acts[2]["typeProperties"]["storedProcedureName"] = "usp_totally_different"
    p["properties"]["parameters"]["p_env"]["defaultValue"] = "prod"
    assert fingerprint_of(p) == base


def test_reordering_activities_keeps_fingerprint() -> None:
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"].reverse()
    assert fingerprint_of(p) == base


def test_reordering_switch_cases_keeps_fingerprint() -> None:
    p = pipeline_json("PL_Nested")
    base = fingerprint_of(p)
    p["properties"]["activities"][1]["typeProperties"]["cases"].reverse()
    assert fingerprint_of(p) == base


# Sensitivity
def test_adding_activity_changes_fingerprint() -> None:
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"].append({"name": "Extra", "type": "Wait", "typeProperties": {}})
    assert fingerprint_of(p) != base


def test_sink_db_to_file_changes_fingerprint() -> None:
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    copy_act = p["properties"]["activities"][1]["typeProperties"]["activities"][0]
    copy_act["outputs"][0]["referenceName"] = "DS_Blob_File"
    _, text = fingerprint_of(p)
    assert text != base[1] and "Copy(file->file)" in text


def test_condition_change_changes_fingerprint() -> None:
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"][3]["dependsOn"][0]["dependencyConditions"] = ["Failed"]
    assert fingerprint_of(p) != base


def test_sequential_foreach_changes_fingerprint() -> None:
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"][1]["typeProperties"]["isSequential"] = True
    fid, text = fingerprint_of(p)
    assert fid != base[0] and "ForEachSeq[" in text


def test_container_formats_and_ascii() -> None:
    _, text = fingerprint_of(pipeline_json("PL_Nested"))
    assert text == ("ForEachSeq[If[T: Until[Wait] | F: SetVar]] + "
                    "Switch[Copy(file->db) | Wait || default: Fail]")
    assert text.isascii()


def test_cycle_and_unknown_dependency_warn(scan) -> None:
    msgs = [w["message"] for w in read_csv(scan["out"] / "warnings.csv")]
    assert any("cycle" in m.lower() for m in msgs)
    assert any("unknown activity 'Nope'" in m for m in msgs)
    fps = {r["pipeline_name"]: r for r in read_csv(scan["out"] / "pipeline_fingerprints.csv")}
    assert json.dumps(fps["PL_Cycle"]["fingerprint_text"]).count("Wait") == 3
