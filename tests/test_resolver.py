"""Resolver tests.

Covers spec Section 10 "Resolver": the activity -> dataset -> linked service -> integration
runtime chain, the AutoResolve default, on-prem detection and the -onprem suffix, and the
handling of missing references.
"""

from __future__ import annotations

from conftest import CATEGORIES, REPO

from adf_discovery_agent.loader import iter_activities, load_repo
from adf_discovery_agent.resolver import Resolver
from adf_discovery_agent.warnings_log import WarningsLog


def _resolved():
    """Load and resolve the fixture repository.

    Returns:
        (repo, resolver, activities keyed by (pipeline name, activity name), warnings log).
    """
    w = WarningsLog()
    repo = load_repo(REPO, w)
    r = Resolver(repo, CATEGORIES, w)
    r.resolve_all()
    acts = {(a.pipeline_name, a.name): a for p in repo.pipelines.values() for a in iter_activities(p.activities)}
    return repo, r, acts, w


def test_copy_resolves_source_and_sink() -> None:
    """A Copy resolves its source and sink datasets, categories and linked services."""
    _, _, acts, _ = _resolved()
    a = acts[("PL_Load_Sales", "CopyToStaging")]
    assert a.source_datasets == ["DS_Blob_File"] and a.sink_datasets == ["DS_Sql_Generic"]
    assert a.source_category == "file" and a.sink_category == "db"
    assert a.linked_services == ["LS_AzSql", "LS_Blob"]


def test_no_connect_via_is_auto_resolve_managed() -> None:
    """A linked service without connectVia uses AutoResolveIntegrationRuntime, which is Managed."""
    repo, r, _, _ = _resolved()
    ls = repo.linked_services["LS_AzSql"]
    assert ls.integration_runtime == "AutoResolveIntegrationRuntime"
    assert r.ir_type(ls.integration_runtime) == "Managed"


def test_selfhosted_is_onprem_with_suffix() -> None:
    """A linked service on a SelfHosted runtime is on-prem and its category gets -onprem."""
    _, r, acts, _ = _resolved()
    assert r.ls_is_onprem("LS_OnPrem_Sql")
    assert r.ls_category("LS_OnPrem_Sql") == "db-onprem"
    assert acts[("PL_OnPrem", "FromErp")].uses_onprem


def test_missing_references_warn_and_are_unknown() -> None:
    """Missing datasets, linked services and runtimes produce warnings and the unknown category."""
    _, r, acts, w = _resolved()
    assert acts[("PL_Simple", "Missing")].source_category == "unknown"
    assert acts[("PL_Simple", "NoLs")].source_category == "unknown"
    msgs = " ".join(x["message"] for x in w.rows)
    assert "DS_DoesNotExist" in msgs and "LS_Nope" in msgs
    assert r.ir_type("IR_Missing", "LS_Rest") == "Unknown"
    assert any(x["object_type"] == "integrationRuntime" and x["object_name"] == "IR_Missing" for x in w.rows)
    assert r.ls_category("LS_Weird") == "other"
