"""Builds the inventory rows (Sections 7.1 - 7.4) and the complexity rating (7.1.1)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .fingerprint import FingerprintResult, max_nesting_depth
from .models import UNRESOLVED, Estate, Pipeline
from .resolver import Resolver

PIPELINE_COLUMNS = ["pipeline_name", "folder", "total_activity_count", "top_level_activity_count",
                    "max_nesting_depth", "activity_types", "parameter_count", "parameter_names", "variable_count",
                    "calls_pipelines", "called_by_pipelines", "triggers", "has_trigger", "uses_onprem",
                    "uses_dataflow", "linked_services_used", "possibly_unused", "complexity", "complexity_reasons"]
ACTIVITY_COLUMNS = ["pipeline_name", "activity_name", "activity_type", "short_label", "parent_activity", "branch",
                    "nesting_depth", "level", "depends_on", "dependency_prefix", "source_datasets", "sink_datasets",
                    "linked_services", "source_category", "sink_category", "child_pipeline", "wait_on_completion",
                    "dataflow_name", "is_sequential", "batch_count", "timeout", "retry"]
CONNECTION_COLUMNS = ["linked_service_name", "linked_service_type", "category", "integration_runtime",
                      "integration_runtime_type", "is_onprem", "is_parameterized", "uses_key_vault",
                      "dataset_count", "pipeline_count", "pipelines"]
TRIGGER_COLUMNS = ["trigger_name", "trigger_type", "runtime_state", "pipelines", "frequency", "interval",
                   "start_time", "time_zone", "schedule_details", "event_details"]
FINGERPRINT_COLUMNS = ["pipeline_name", "fingerprint_id", "fingerprint_text", "activity_count", "max_nesting_depth"]
PATTERN_COLUMNS = ["rank", "fingerprint_id", "fingerprint_text", "pipeline_count", "percent_of_pipelines",
                   "cumulative_percent", "example_pipelines", "uses_onprem_count"]

# Columns whose list values keep their natural order instead of being sorted.
UNSORTED_LIST_COLUMNS = {"depends_on", "example_pipelines", "primary_key", "lookup_activities_ordered"}


@dataclass
class Inventory:
    """All inventory tables as typed rows (lists, bools and ints kept native)."""

    pipelines: list[dict[str, Any]] = field(default_factory=list)
    activities: list[dict[str, Any]] = field(default_factory=list)
    connections: list[dict[str, Any]] = field(default_factory=list)
    triggers: list[dict[str, Any]] = field(default_factory=list)
    fingerprints: list[dict[str, Any]] = field(default_factory=list)
    patterns: list[dict[str, Any]] = field(default_factory=list)
    onprem_pipelines: set[str] = field(default_factory=set)


def pipeline_linked_services(pl: Pipeline) -> set[str]:
    """Linked services used by a pipeline, via datasets or directly."""
    return {ls for a in pl.all_activities() for ls in a.linked_services}


def onprem_pipelines(estate: Estate) -> set[str]:
    """Pipelines with any activity resolving to an on-prem linked service."""
    return {n for n, pl in estate.pipelines.items() if any(a.uses_onprem for a in pl.all_activities())}


def rate_complexity(pl: Pipeline, total: int, depth: int, uses_onprem: bool, calls: list[str],
                    labels: dict[str, str], cfg: dict[str, Any]) -> tuple[str, list[str]]:
    """Low / Medium / High with reasons, per Section 7.1.1 (thresholds from complexity.json)."""
    acts = pl.all_activities()
    types = {a.type for a in acts}
    hi, md = cfg["high"], cfg["medium"]
    high: list[str] = []
    if uses_onprem:
        high.append("onprem_source")
    complex_types = set(hi["complex_activity_types"])
    prefixes = tuple(hi.get("complex_activity_prefixes", []))
    for t in sorted(types):
        unknown = t not in labels and hi.get("other_label_is_complex", True)
        if t in complex_types or (prefixes and t.startswith(prefixes)) or unknown:
            high.append(f"complex_activity:{t}")
    if depth >= hi["deep_nesting_min_depth"]:
        high.append("deep_nesting")
    if total > hi["many_activities_above"]:
        high.append("many_activities")
    if high:
        return "High", high
    medium: list[str] = []
    if md["moderate_activities_min"] <= total <= md["moderate_activities_max"]:
        medium.append("moderate_activities")
    if depth == md["container_depth"]:
        medium.append("has_container")
    if calls:
        medium.append("calls_children")
    if types & set(md["external_call_types"]):
        medium.append("external_call")
    if any(c != "Succeeded" for a in acts for d in a.depends_on for c in d.conditions):
        medium.append("error_handling_path")
    if medium:
        return "Medium", medium
    return "Low", ["simple"]


def build_inventory(estate: Estate, resolver: Resolver, fps: FingerprintResult, labels: dict[str, str],
                    complexity_cfg: dict[str, Any]) -> Inventory:
    """Build every inventory table from a resolved, fingerprinted estate."""
    inv = Inventory(onprem_pipelines=onprem_pipelines(estate))
    calls: dict[str, list[str]] = {}
    called_by: dict[str, set[str]] = defaultdict(set)
    for name, pl in estate.pipelines.items():
        children = sorted({a.child_pipeline for a in pl.all_activities()
                           if a.child_pipeline and a.child_pipeline != UNRESOLVED})
        calls[name] = children
        for c in children:
            called_by[c].add(name)
    triggered_by: dict[str, set[str]] = defaultdict(set)
    for tr in estate.triggers.values():
        for p in tr.pipelines:
            triggered_by[p].add(tr.name)

    ls_pipelines: dict[str, set[str]] = defaultdict(set)
    for name in sorted(estate.pipelines):
        pl = estate.pipelines[name]
        acts = pl.all_activities()
        depth = max_nesting_depth(pl)
        uses_onprem = name in inv.onprem_pipelines
        lss = pipeline_linked_services(pl)
        for ls in lss:
            ls_pipelines[ls].add(name)
        rating, reasons = rate_complexity(pl, len(acts), depth, uses_onprem, calls[name], labels, complexity_cfg)
        trig = sorted(triggered_by.get(name, set()))
        cb = sorted(called_by.get(name, set()))
        inv.pipelines.append({
            "pipeline_name": name, "folder": pl.folder, "total_activity_count": len(acts),
            "top_level_activity_count": len(pl.activities), "max_nesting_depth": depth,
            "activity_types": sorted({a.type for a in acts}), "parameter_count": len(pl.parameters),
            "parameter_names": sorted(pl.parameters), "variable_count": len(pl.variables),
            "calls_pipelines": calls[name], "called_by_pipelines": cb, "triggers": trig,
            "has_trigger": bool(trig), "uses_onprem": uses_onprem,
            "uses_dataflow": any(a.type == "ExecuteDataFlow" for a in acts),
            "linked_services_used": sorted(lss), "possibly_unused": not trig and not cb,
            "complexity": rating, "complexity_reasons": reasons,
        })
        fid, text = fps.by_pipeline[name]
        inv.fingerprints.append({"pipeline_name": name, "fingerprint_id": fid, "fingerprint_text": text,
                                 "activity_count": len(acts), "max_nesting_depth": depth})
        for a in acts:
            inv.activities.append({
                "pipeline_name": name, "activity_name": a.name, "activity_type": a.type,
                "short_label": a.short_label, "parent_activity": a.parent_activity, "branch": a.branch,
                "nesting_depth": a.nesting_depth, "level": a.level,
                "depends_on": [f"{d.activity}:{','.join(d.conditions)}" for d in a.depends_on],
                "dependency_prefix": a.dependency_prefix,
                "source_datasets": sorted(set(a.input_datasets if a.type == "Copy" else ([a.dataset] if a.dataset else []))),
                "sink_datasets": sorted(set(a.output_datasets)), "linked_services": a.linked_services,
                "source_category": a.source_category, "sink_category": a.sink_category,
                "child_pipeline": a.child_pipeline,
                "wait_on_completion": a.wait_on_completion if a.type == "ExecutePipeline" else None,
                "dataflow_name": a.dataflow_name,
                "is_sequential": a.is_sequential if a.type == "ForEach" else None,
                "batch_count": a.batch_count if a.type == "ForEach" else None,
                "timeout": a.timeout, "retry": a.retry,
            })

    ds_count: dict[str, int] = defaultdict(int)
    for ds in estate.datasets.values():
        if ds.linked_service:
            ds_count[ds.linked_service] += 1
    for name in sorted(estate.linked_services):
        ls = estate.linked_services[name]
        ir_type = resolver.ir_type(ls.integration_runtime, name)
        pls = sorted(ls_pipelines.get(name, set()))
        inv.connections.append({
            "linked_service_name": name, "linked_service_type": ls.type, "category": resolver.ls_category(name),
            "integration_runtime": ls.integration_runtime, "integration_runtime_type": ir_type,
            "is_onprem": ir_type == "SelfHosted", "is_parameterized": ls.has_parameters,
            "uses_key_vault": ls.uses_key_vault, "dataset_count": ds_count.get(name, 0),
            "pipeline_count": len(pls), "pipelines": pls,
        })
    for name in sorted(estate.triggers):
        tr = estate.triggers[name]
        inv.triggers.append({
            "trigger_name": name, "trigger_type": tr.type, "runtime_state": tr.runtime_state,
            "pipelines": sorted(tr.pipelines), "frequency": tr.frequency, "interval": tr.interval,
            "start_time": tr.start_time, "time_zone": tr.time_zone, "schedule_details": tr.schedule_details,
            "event_details": tr.event_details,
        })
    inv.patterns = fps.candidates
    return inv
