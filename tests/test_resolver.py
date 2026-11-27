"""Resolver tests: dataset -> linked service -> integration runtime and categories."""
from __future__ import annotations

import json

from adf_discovery_agent.__main__ import _load_json
from adf_discovery_agent.loader import load_estate
from adf_discovery_agent.resolver import Resolver
from adf_discovery_agent.warnings_log import WarningsLog
from conftest import REPO


def resolved(repo=REPO):
    w = WarningsLog()
    e = load_estate(repo, w)
    r = Resolver(e, _load_json(None, "categories.json"), w)
    r.resolve_all()
    return e, r, w


def test_copy_resolves_source_and_sink():
    e, r, _ = resolved()
    a = e.pipelines["PL_Simple_Low"].activities[0]
    assert (a.source_category, a.sink_category) == ("file", "db")
    assert a.linked_services == ["LS_AzSql", "LS_Blob"]
    assert r.ir_type(e.linked_services["LS_Blob"].integration_runtime) == "Managed"


def test_no_connect_via_is_autoresolve_managed():
    e, r, _ = resolved()
    ls = e.linked_services["LS_AzSql"]
    assert ls.integration_runtime == "AutoResolveIntegrationRuntime"
    assert r.ir_type(ls.integration_runtime) == "Managed"


def test_selfhosted_is_onprem_with_suffix():
    e, r, _ = resolved()
    assert r.ls_is_onprem("LS_SqlOnPrem")
    assert r.ls_category("LS_SqlOnPrem") == "db-onprem"
    a = e.pipelines["PL_High_OnPrem"].activities[0]
    assert a.source_category == "db-onprem" and a.uses_onprem


def test_missing_references_warn_and_unknown():
    e, r, w = resolved()
    acts = {a.name: a for a in e.pipelines["PL_MissingRefs"].all_activities()}
    assert acts["CopyMissing"].source_category == "unknown"
    assert acts["CopyMissing"].sink_category == "unknown"
    assert acts["CopyBadDep"].source_category == "unknown"
    msgs = " | ".join(x.message for x in w.items)
    assert "Referenced dataset 'DS_DoesNotExist' not found" in msgs
    assert "Unresolved (expression-based) output dataset" in msgs
    assert "Referenced linked service 'LS_DoesNotExist' not found" in msgs


def test_missing_ir_unknown_and_other_category():
    e, r, w = resolved()
    assert r.ir_type("IR_Missing", "LS_MissingIR") == "Unknown"
    assert r.ls_category("LS_Weird") == "other"
    assert any("MadeUpStore" in x.message for x in w.items)


def test_key_vault_detected():
    e, _, _ = resolved()
    assert e.linked_services["LS_KV_Sql"].uses_key_vault
    assert not e.linked_services["LS_AzSql"].uses_key_vault


def test_multiple_inputs_join_categories(repo_copy):
    p = repo_copy / "pipeline" / "PL_Simple_Low.json"
    d = json.loads(p.read_text())
    d["properties"]["activities"][0]["inputs"].append({"referenceName": "DS_Sql_Generic", "type": "DatasetReference"})
    p.write_text(json.dumps(d))
    e, _, _ = resolved(repo_copy)
    assert e.pipelines["PL_Simple_Low"].activities[0].source_category == "db/file"
