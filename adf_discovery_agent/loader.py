"""Reads ADF objects from a Git-format repository (one folder per object type)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from .models import (AUTO_IR, UNRESOLVED, Activity, DataFlow, Dataset, Dependency, IntegrationRuntime,
                     LinkedService, Pipeline, Repo, Trigger)
from .warnings_log import WarningsLog

log = logging.getLogger("adf_discovery_agent")

FOLDERS = ["pipeline", "dataset", "linkedService", "trigger", "dataflow", "integrationRuntime"]


def ref_name(value: Any, warnings: WarningsLog, object_type: str, object_name: str,
             pipeline_name: str = "", what: str = "reference") -> Optional[str]:
    """Return a referenceName as a string, None if absent, or UNRESOLVED (with a warning) if not a plain string."""
    if value is None:
        return None
    if isinstance(value, dict):
        if "referenceName" not in value:
            return None
        value = value["referenceName"]
    if isinstance(value, str) and value and not value.startswith("@"):
        return value
    warnings.add(object_type, object_name, f"Unresolved (expression-based) {what}", pipeline_name)
    return UNRESOLVED


def _as_str(value: Any) -> str:
    """Render a scalar or expression value as a short string."""
    if value is None:
        return ""
    if isinstance(value, dict) and "value" in value:
        return str(value["value"])
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), sort_keys=True)
    return str(value)


def _read_json_files(root: Path, folder: str, warnings: WarningsLog) -> list[tuple[Path, dict[str, Any]]]:
    """Read all JSON files in one object folder, skipping and warning on bad files."""
    path = root / folder
    if not path.is_dir():
        log.info("Folder '%s' not found; treating as zero objects", folder)
        return []
    out = []
    for f in sorted(path.iterdir()):
        if not f.is_file() or f.suffix.lower() != ".json":
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            warnings.add("file", str(f.relative_to(root)), f"Could not parse JSON file: {exc}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("name"), str) or \
                not isinstance(data.get("properties"), dict):
            warnings.add("file", str(f.relative_to(root)), "File has no top-level 'name' and 'properties'")
            continue
        out.append((f, data))
    return out


def _uses_key_vault(obj: Any) -> bool:
    """True if any nested object has type AzureKeyVaultSecret."""
    if isinstance(obj, dict):
        if obj.get("type") == "AzureKeyVaultSecret":
            return True
        return any(_uses_key_vault(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_uses_key_vault(v) for v in obj)
    return False


def parse_activities(items: Any, pipeline_name: str, warnings: WarningsLog, parent: str = "",
                     branch: str = "", depth: int = 0) -> list[Activity]:
    """Parse an activity list recursively, including container inner lists."""
    result: list[Activity] = []
    if not isinstance(items, list):
        return result
    for raw in items:
        if not isinstance(raw, dict):
            warnings.add("activity", str(raw)[:80], "Activity entry is not an object", pipeline_name)
            continue
        try:
            result.append(_parse_activity(raw, pipeline_name, warnings, parent, branch, depth))
        except Exception as exc:  # one bad activity must not stop the scan
            warnings.add("activity", str(raw.get("name", "")), f"Could not parse activity: {exc}", pipeline_name)
    return result


def _parse_activity(raw: dict[str, Any], pipeline_name: str, warnings: WarningsLog, parent: str,
                    branch: str, depth: int) -> Activity:
    """Parse one activity dict."""
    tp = raw.get("typeProperties") if isinstance(raw.get("typeProperties"), dict) else {}
    policy = raw.get("policy") if isinstance(raw.get("policy"), dict) else {}
    deps = []
    for d in raw.get("dependsOn") or []:
        if isinstance(d, dict) and isinstance(d.get("activity"), str):
            conds = [c for c in d.get("dependencyConditions") or [] if isinstance(c, str)] or ["Succeeded"]
            deps.append(Dependency(d["activity"], conds))
    state = raw.get("state") or "Active"
    act = Activity(
        name=str(raw.get("name", "")), type=str(raw.get("type", "")), pipeline_name=pipeline_name,
        depends_on=deps, timeout=_as_str(policy.get("timeout")), retry=_as_str(policy.get("retry")),
        state=state, on_inactive_mark_as=(raw.get("onInactiveMarkAs") or "Succeeded") if state == "Inactive" else "",
        type_properties=tp, raw=raw, parent=parent, branch=branch, nesting_depth=depth)
    kids = depth + 1
    if act.type in ("ForEach", "Until"):
        act.inner.append(("loop", parse_activities(tp.get("activities"), pipeline_name, warnings, act.name,
                                                   "loop", kids)))
        if act.type == "ForEach":
            act.is_sequential = bool(tp.get("isSequential", False))
            act.batch_count = tp.get("batchCount")
    elif act.type == "IfCondition":
        for key, br in (("ifTrueActivities", "ifTrue"), ("ifFalseActivities", "ifFalse")):
            act.inner.append((br, parse_activities(tp.get(key), pipeline_name, warnings, act.name, br, kids)))
    elif act.type == "Switch":
        cases = tp.get("cases") if isinstance(tp.get("cases"), list) else []
        act.case_count = len(cases)
        for case in cases:
            if isinstance(case, dict):
                br = f"case:{case.get('value', '')}"
                act.inner.append((br, parse_activities(case.get("activities"), pipeline_name, warnings,
                                                       act.name, br, kids)))
        act.inner.append(("default", parse_activities(tp.get("defaultActivities"), pipeline_name, warnings,
                                                      act.name, "default", kids)))
    return act


def iter_activities(activities: list[Activity]):
    """Yield every activity in a list, depth-first, including nested ones."""
    for a in activities:
        yield a
        for _, inner in a.inner:
            yield from iter_activities(inner)


def iter_activity_lists(activities: list[Activity]):
    """Yield every activity list (the given one and all inner lists)."""
    yield activities
    for a in activities:
        for _, inner in a.inner:
            yield from iter_activity_lists(inner)


def load_repo(root: str | Path, warnings: WarningsLog) -> Repo:
    """Load all supported object folders from an ADF Git repository root."""
    root = Path(root)
    repo = Repo(root=str(root))
    for f, d in _read_json_files(root, "pipeline", warnings):
        try:
            p = d["properties"]
            folder = p.get("folder", {}).get("name", "") if isinstance(p.get("folder"), dict) else ""
            pl = Pipeline(name=d["name"], folder=folder or "", description=str(p.get("description") or ""),
                          parameters=list((p.get("parameters") or {}).keys()),
                          variables=list((p.get("variables") or {}).keys()),
                          concurrency=p.get("concurrency"), file_path=str(f))
            pl.activities = parse_activities(p.get("activities"), pl.name, warnings)
            repo.pipelines[pl.name] = pl
        except Exception as exc:
            warnings.add("pipeline", d.get("name", str(f)), f"Could not parse pipeline: {exc}")
    for f, d in _read_json_files(root, "dataset", warnings):
        p = d["properties"]
        ls = ref_name(p.get("linkedServiceName"), warnings, "dataset", d["name"], what="linked service reference")
        repo.datasets[d["name"]] = Dataset(
            name=d["name"], type=str(p.get("type", "")), linked_service=ls, has_parameters=bool(p.get("parameters")),
            type_properties=p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {})
    for f, d in _read_json_files(root, "linkedService", warnings):
        p = d["properties"]
        ir = ref_name(p.get("connectVia"), warnings, "linkedService", d["name"], what="integration runtime") or AUTO_IR
        tp = p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {}
        repo.linked_services[d["name"]] = LinkedService(
            name=d["name"], type=str(p.get("type", "")), integration_runtime=ir,
            has_parameters=bool(p.get("parameters")), uses_key_vault=_uses_key_vault(tp), type_properties=tp)
    for f, d in _read_json_files(root, "integrationRuntime", warnings):
        repo.integration_runtimes[d["name"]] = IntegrationRuntime(d["name"], str(d["properties"].get("type", "")))
    for f, d in _read_json_files(root, "trigger", warnings):
        repo.triggers[d["name"]] = _parse_trigger(d, warnings)
    for f, d in _read_json_files(root, "dataflow", warnings):
        p = d["properties"]
        tp = p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {}
        repo.dataflows[d["name"]] = DataFlow(
            d["name"], str(p.get("type", "")), len(tp.get("sources") or []), len(tp.get("sinks") or []),
            len(tp.get("transformations") or []))
    return repo


def _parse_trigger(d: dict[str, Any], warnings: WarningsLog) -> Trigger:
    """Parse one trigger file."""
    p = d["properties"]
    tp = p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {}
    t = Trigger(name=d["name"], type=str(p.get("type", "")), runtime_state=str(p.get("runtimeState") or ""))
    refs = []
    if isinstance(p.get("pipeline"), dict):
        refs.append(p["pipeline"].get("pipelineReference"))
    for item in p.get("pipelines") or []:
        if isinstance(item, dict):
            refs.append(item.get("pipelineReference"))
    for r in refs:
        name = ref_name(r, warnings, "trigger", t.name, what="pipeline reference")
        if name:
            t.pipelines.append(name)
    t.pipelines = sorted(set(t.pipelines))
    if t.type == "ScheduleTrigger":
        rec = tp.get("recurrence") if isinstance(tp.get("recurrence"), dict) else {}
        t.frequency, t.interval = _as_str(rec.get("frequency")), _as_str(rec.get("interval"))
        t.start_time, t.time_zone = _as_str(rec.get("startTime")), _as_str(rec.get("timeZone"))
        if rec.get("schedule"):
            t.schedule_details = json.dumps(rec["schedule"], separators=(",", ":"), sort_keys=True)
    elif t.type == "TumblingWindowTrigger":
        t.frequency, t.interval = _as_str(tp.get("frequency")), _as_str(tp.get("interval"))
        t.start_time = _as_str(tp.get("startTime"))
    elif t.type in ("BlobEventsTrigger", "CustomEventsTrigger"):
        events = tp.get("events") or []
        events = ";".join(str(e) for e in events) if isinstance(events, list) else str(events)
        t.event_details = (f"beginsWith={_as_str(tp.get('blobPathBeginsWith'))};"
                           f"endsWith={_as_str(tp.get('blobPathEndsWith'))};events={events}")
    return t
