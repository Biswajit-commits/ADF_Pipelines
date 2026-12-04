"""Fingerprint invariance, sensitivity and worked example tests (Sections 8 and 9).

Invariance tests prove that names, values and ordering never change a fingerprint.
Sensitivity tests prove that real structural changes always do.
Together they show that pipelines with the same fingerprint really share one shape.
"""

from __future__ import annotations

import json

from conftest import fingerprint_of, pipeline_json, read_csv

# Expected fingerprint text from spec Section 9.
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
    """Section 9: PL_Load_Sales gives the expected text, and PL_Load_HR gets the same text and ID."""
    sid, stext = fingerprint_of(pipeline_json("PL_Load_Sales"))
    hid, htext = fingerprint_of(pipeline_json("PL_Load_HR"))
    assert stext == EXPECTED
    assert htext == EXPECTED and hid == sid and len(sid) == 10


def test_worked_example_levels(scan) -> None:
    """Section 9: dependency levels match the spec (inner list levels restart at 0)."""
    acts = {a["activity_name"]: a["level"] for a in read_csv(scan["out"] / "activity_inventory.csv")
            if a["pipeline_name"] == "PL_Load_Sales"}
    assert acts == {"GetTableList": "0", "LoopTables": "1", "CopyToStaging": "0", "MergeSales": "2",
                    "LogSuccess": "3", "SendAlert": "3"}


def test_worked_example_in_output(scan) -> None:
    """The worked example appears in the CSV outputs, and an empty pipeline gets the text EMPTY."""
    fps = {r["pipeline_name"]: r for r in read_csv(scan["out"] / "pipeline_fingerprints.csv")}
    assert fps["PL_Load_Sales"]["fingerprint_text"] == EXPECTED
    assert fps["PL_Load_Sales"]["fingerprint_id"] == fps["PL_Load_HR"]["fingerprint_id"]
    pats = read_csv(scan["out"] / "pattern_candidates.csv")
    assert pats[0]["fingerprint_text"] == EXPECTED and pats[0]["pipeline_count"] == "2"
    assert fps["PL_Empty"]["fingerprint_text"] == "EMPTY"


# Invariance
def test_renaming_activities_keeps_fingerprint() -> None:
    """Renaming every activity (and its references) does not change the fingerprint."""
    for name in ("PL_Load_Sales", "PL_Nested"):
        p = pipeline_json(name)
        base = fingerprint_of(p)
        _rename_all(p["properties"]["activities"])
        assert fingerprint_of(p) == base


def test_changing_names_and_values_keeps_fingerprint() -> None:
    """Changing table names, procedure names and parameter values does not change the fingerprint."""
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    acts = p["properties"]["activities"]
    acts[0]["typeProperties"]["source"]["sqlReaderQuery"] = "SELECT * FROM other.tbl"
    acts[2]["typeProperties"]["storedProcedureName"] = "usp_totally_different"
    p["properties"]["parameters"]["p_env"]["defaultValue"] = "prod"
    assert fingerprint_of(p) == base


def test_reordering_activities_keeps_fingerprint() -> None:
    """Reordering activities in the JSON file does not change the fingerprint."""
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"].reverse()
    assert fingerprint_of(p) == base


def test_reordering_switch_cases_keeps_fingerprint() -> None:
    """Reordering Switch cases does not change the fingerprint."""
    p = pipeline_json("PL_Nested")
    base = fingerprint_of(p)
    p["properties"]["activities"][1]["typeProperties"]["cases"].reverse()
    assert fingerprint_of(p) == base


# Sensitivity
def test_adding_activity_changes_fingerprint() -> None:
    """Adding an activity changes the fingerprint."""
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"].append({"name": "Extra", "type": "Wait", "typeProperties": {}})
    assert fingerprint_of(p) != base


def test_sink_db_to_file_changes_fingerprint() -> None:
    """Changing a Copy sink from a db dataset to a file dataset changes the fingerprint."""
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    copy_act = p["properties"]["activities"][1]["typeProperties"]["activities"][0]
    copy_act["outputs"][0]["referenceName"] = "DS_Blob_File"
    _, text = fingerprint_of(p)
    assert text != base[1] and "Copy(file->file)" in text


def test_condition_change_changes_fingerprint() -> None:
    """Changing a dependency condition from Succeeded to Failed changes the fingerprint."""
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"][3]["dependsOn"][0]["dependencyConditions"] = ["Failed"]
    assert fingerprint_of(p) != base


def test_sequential_foreach_changes_fingerprint() -> None:
    """Making a ForEach sequential changes the fingerprint (ForEach -> ForEachSeq)."""
    p = pipeline_json("PL_Load_Sales")
    base = fingerprint_of(p)
    p["properties"]["activities"][1]["typeProperties"]["isSequential"] = True
    fid, text = fingerprint_of(p)
    assert fid != base[0] and "ForEachSeq[" in text


def test_container_formats_and_ascii() -> None:
    """Nested container formats match the spec exactly, and the text is plain ASCII."""
    _, text = fingerprint_of(pipeline_json("PL_Nested"))
    assert text == ("ForEachSeq[If[T: Until[Wait] | F: SetVar]] + "
                    "Switch[Copy(file->db) | Wait || default: Fail]")
    assert text.isascii()


def test_cycle_and_unknown_dependency_warn(scan) -> None:
    """Dependency cycles and unknown dependencies produce warnings without losing activities."""
    msgs = [w["message"] for w in read_csv(scan["out"] / "warnings.csv")]
    assert any("cycle" in m.lower() for m in msgs)
    assert any("unknown activity 'Nope'" in m for m in msgs)
    fps = {r["pipeline_name"]: r for r in read_csv(scan["out"] / "pipeline_fingerprints.csv")}
    assert json.dumps(fps["PL_Cycle"]["fingerprint_text"]).count("Wait") == 3
