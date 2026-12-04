"""Builds the pipeline, activity, connection and trigger inventories (Sections 7.1 to 7.4).

inventory.py builds the four main inventory tables of the discovery report: pipelines, activities, connections and triggers. 

It also gives each pipeline a complexity rating.

"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .fingerprint import dependency_prefix, max_nesting_depth, short_label
from .loader import iter_activities
from .models import UNRESOLVED, Activity, Repo
from .resolver import Resolver
from .warnings_log import WarningsLog


def rate_complexity(pl_row: dict[str, Any], acts: list[Activity], labels: dict[str, str],
                    cfg: dict[str, Any]) -> tuple[str, list[str]]:
    """Return (rating, reasons) per Section 7.1.1 using config/complexity.json."""
    hi, med = cfg.get("high", {}), cfg.get("medium", {})
    types = {a.type for a in acts}
    reasons: list[str] = []
    if pl_row["uses_onprem"]:
        reasons.append("onprem_source")
    complex_types = set(hi.get("complex_activity_types", []))
    prefixes = tuple(hi.get("complex_activity_type_prefixes", []))
    for t in sorted(types):
        if t in complex_types or (prefixes and t.startswith(prefixes)) or \
                (hi.get("other_label_is_complex", True) and t not in labels):
            reasons.append(f"complex_activity:{t}")
    if pl_row["max_nesting_depth"] >= hi.get("min_nesting_depth", 2):
        reasons.append("deep_nesting")
    if pl_row["total_activity_count"] > hi.get("activity_count_greater_than", 25):
        reasons.append("many_activities")
    if reasons:
        return "High", reasons
    n = pl_row["total_activity_count"]
    if med.get("min_activity_count", 8) <= n <= med.get("max_activity_count", 25):
        reasons.append("moderate_activities")
    if pl_row["max_nesting_depth"] == med.get("nesting_depth", 1):
        reasons.append("has_container")
    if pl_row["calls_pipelines"]:
        reasons.append("calls_children")
    if types & set(med.get("external_call_types", [])):
        reasons.append("external_call")
    if any(c != "Succeeded" for a in acts for d in a.depends_on for c in d.conditions):
        reasons.append("error_handling_path")
    if reasons:
        return "Medium", reasons
    return "Low", ["simple"]


def build_inventory(repo: Repo, resolver: Resolver, labels: dict[str, str], complexity_cfg: dict[str, Any],
                    warnings: WarningsLog) -> dict[str, list[dict[str, Any]]]:
    """Build all inventory rows. Values are Python types (lists, bools, ints); writers format them."""
    pipelines = sorted(repo.pipelines.values(), key=lambda p: p.name)
    calls: dict[str, set[str]] = {}
    called_by: dict[str, set[str]] = defaultdict(set)
    for pl in pipelines:
        calls[pl.name] = set()
        for a in iter_activities(pl.activities):
            if a.type == "ExecutePipeline" and a.child_pipeline:
                calls[pl.name].add(a.child_pipeline)
                if a.child_pipeline != UNRESOLVED:
                    if a.child_pipeline not in repo.pipelines:
                        warnings.add("activity", a.name, f"Referenced pipeline '{a.child_pipeline}' not found",
                                     pl.name)
                    called_by[a.child_pipeline].add(pl.name)
    triggered: dict[str, set[str]] = defaultdict(set)
    for t in repo.triggers.values():
        for p in t.pipelines:
            if p != UNRESOLVED and p not in repo.pipelines:
                warnings.add("trigger", t.name, f"Referenced pipeline '{p}' not found")
            triggered[p].add(t.name)

    pipeline_rows, activity_rows = [], []
    ls_pipelines: dict[str, set[str]] = defaultdict(set)
    for pl in pipelines:
        acts = list(iter_activities(pl.activities))
        lss = sorted({ls for a in acts for ls in a.linked_services})
        for ls in lss:
            ls_pipelines[ls].add(pl.name)
        row = {
            "pipeline_name": pl.name, "folder": pl.folder, "total_activity_count": len(acts),
            "top_level_activity_count": len(pl.activities), "max_nesting_depth": max_nesting_depth(pl),
            "activity_types": sorted({a.type for a in acts}), "parameter_count": len(pl.parameters),
            "parameter_names": sorted(pl.parameters), "variable_count": len(pl.variables),
            "calls_pipelines": sorted(calls[pl.name]), "called_by_pipelines": sorted(called_by[pl.name]),
            "triggers": sorted(triggered[pl.name]), "has_trigger": bool(triggered[pl.name]),
            "uses_onprem": any(a.uses_onprem for a in acts),
            "uses_dataflow": any(a.type == "ExecuteDataFlow" for a in acts), "linked_services_used": lss,
            "possibly_unused": not triggered[pl.name] and not called_by[pl.name],
        }
        row["complexity"], row["complexity_reasons"] = rate_complexity(row, acts, labels, complexity_cfg)
        pipeline_rows.append(row)
        for a in acts:
            activity_rows.append(_activity_row(a, labels, warnings))

    connection_rows = []
    for ls in sorted(repo.linked_services.values(), key=lambda x: x.name):
        ir_type = resolver.ir_type(ls.integration_runtime, ls.name)
        connection_rows.append({
            "linked_service_name": ls.name, "linked_service_type": ls.type, "category": resolver.ls_category(ls.name),
            "integration_runtime": ls.integration_runtime, "integration_runtime_type": ir_type,
            "is_onprem": ir_type == "SelfHosted", "is_parameterized": ls.has_parameters,
            "uses_key_vault": ls.uses_key_vault,
            "dataset_count": sum(1 for d in repo.datasets.values() if d.linked_service == ls.name),
            "pipeline_count": len(ls_pipelines[ls.name]), "pipelines": sorted(ls_pipelines[ls.name])})

    trigger_rows = [{
        "trigger_name": t.name, "trigger_type": t.type, "runtime_state": t.runtime_state, "pipelines": t.pipelines,
        "frequency": t.frequency, "interval": t.interval, "start_time": t.start_time, "time_zone": t.time_zone,
        "schedule_details": t.schedule_details, "event_details": t.event_details,
    } for t in sorted(repo.triggers.values(), key=lambda x: x.name)]
    return {"pipelines": pipeline_rows, "activities": activity_rows, "connections": connection_rows,
            "triggers": trigger_rows}


def _activity_row(a: Activity, labels: dict[str, str], warnings: WarningsLog) -> dict[str, Any]:
    """One activity_inventory row."""
    return {
        "pipeline_name": a.pipeline_name, "activity_name": a.name, "activity_type": a.type,
        "short_label": short_label(a, labels, warnings), "parent_activity": a.parent, "branch": a.branch,
        "nesting_depth": a.nesting_depth, "level": a.level,
        "depends_on": [f"{d.activity}:{','.join(d.conditions)}" for d in a.depends_on],
        "dependency_prefix": dependency_prefix(a), "source_datasets": sorted(set(a.source_datasets)),
        "sink_datasets": sorted(set(a.sink_datasets)), "linked_services": a.linked_services,
        "source_category": a.source_category, "sink_category": a.sink_category,
        "child_pipeline": a.child_pipeline, "wait_on_completion": a.wait_on_completion,
        "dataflow_name": a.dataflow_name, "is_sequential": a.is_sequential, "batch_count": a.batch_count,
        "timeout": a.timeout, "retry": a.retry, "state": a.state, "on_inactive_mark_as": a.on_inactive_mark_as,
    }

