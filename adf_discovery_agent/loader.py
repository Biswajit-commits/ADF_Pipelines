"""Reads Git-format ADF folders into an Estate.

The Git layout is one input mode behind the InputSource interface, so an ARM template
reader can be added later without touching the parsers.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterator, Protocol

from .models import (AUTO_IR, UNRESOLVED, Activity, DataFlow, Dataset, Dependency, Estate,
                     IntegrationRuntime, LinkedService, Pipeline, Trigger)
from .warnings_log import WarningsLog

log = logging.getLogger("adf_discovery_agent")

# object type -> Git folder name
FOLDERS = {
    "pipeline": "pipeline",
    "dataset": "dataset",
    "linkedService": "linkedService",
    "trigger": "trigger",
    "dataflow": "dataflow",
    "integrationRuntime": "integrationRuntime",
}


class InputSource(Protocol):
    """Yields (object_type, file_label, parsed_json) for every ADF object."""

    def iter_objects(self, warnings: WarningsLog) -> Iterator[tuple[str, str, dict[str, Any]]]:
        """Iterate objects; unreadable files are reported to warnings and skipped."""
        ...


class GitFolderSource:
    """ADF Git repository layout: one folder per object type, one JSON file per object."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.counts: dict[str, int] = {}

    def _folder(self, name: str) -> Path | None:
        exact = self.root / name
        if exact.is_dir():
            return exact
        if self.root.is_dir():
            for p in self.root.iterdir():
                if p.is_dir() and p.name.lower() == name.lower():
                    return p
        return None

    def iter_objects(self, warnings: WarningsLog) -> Iterator[tuple[str, str, dict[str, Any]]]:
        """Iterate every JSON file in the known folders, sorted by file name."""
        for obj_type, folder_name in FOLDERS.items():
            folder = self._folder(folder_name)
            self.counts[obj_type] = 0
            if folder is None:
                log.info("Folder '%s' not found; treating as zero objects", folder_name)
                continue
            for fp in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                if not fp.is_file() or fp.suffix.lower() != ".json":
                    continue
                label = str(fp.relative_to(self.root))
                try:
                    with open(fp, encoding="utf-8-sig") as f:
                        data = json.load(f)
                    if not isinstance(data, dict):
                        raise ValueError("top-level JSON value is not an object")
                    if not isinstance(data.get("properties"), dict):
                        raise ValueError("missing 'properties' object")
                except Exception as exc:  # noqa: BLE001 - one bad file must not stop the scan
                    warnings.add("file", label, f"Could not parse file: {exc}")
                    continue
                self.counts[obj_type] += 1
                yield obj_type, label, data


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _scalar(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v, separators=(",", ":"), sort_keys=True)
    return str(v)


def ref_value(ref: Any, warnings: WarningsLog, object_type: str, object_name: str,
              pipeline_name: str = "", what: str = "reference") -> str:
    """Return referenceName as a plain string, or UNRESOLVED (with a warning) for expressions."""
    if not isinstance(ref, dict) or "referenceName" not in ref:
        return ""
    name = ref.get("referenceName")
    if isinstance(name, str) and name and not name.lstrip().startswith("@"):
        return name
    warnings.add(object_type, object_name, f"Unresolved (expression-based) {what}", pipeline_name)
    return UNRESOLVED


def _has_key_vault(v: Any) -> bool:
    if isinstance(v, dict):
        if v.get("type") == "AzureKeyVaultSecret":
            return True
        return any(_has_key_vault(x) for x in v.values())
    if isinstance(v, list):
        return any(_has_key_vault(x) for x in v)
    return False


DATASET_ACTIVITIES = ("Lookup", "GetMetadata", "Delete", "Validation")
DIRECT_LS_ACTIVITIES = ("SqlServerStoredProcedure", "Script")
OPTIONAL_LS_PREFIXES = ("WebActivity", "WebHook", "AzureFunctionActivity", "Databricks", "HDInsight",
                        "Synapse", "SparkJob", "Custom", "AzureML")


def parse_activity(raw: dict[str, Any], pipeline_name: str, warnings: WarningsLog,
                   parent: str = "", branch: str = "", depth: int = 0) -> Activity:
    """Parse one activity and, recursively, its inner activity lists."""
    tp = _dict(raw.get("typeProperties"))
    policy = _dict(raw.get("policy"))
    name = str(raw.get("name") or "")
    atype = str(raw.get("type") or "")
    deps = []
    for d in _list(raw.get("dependsOn")):
        if isinstance(d, dict) and d.get("activity"):
            conds = [str(c) for c in _list(d.get("dependencyConditions"))] or ["Succeeded"]
            deps.append(Dependency(str(d["activity"]), conds))
    act = Activity(name=name, type=atype, pipeline_name=pipeline_name, depends_on=deps,
                   timeout=_scalar(policy.get("timeout")), retry=_scalar(policy.get("retry")),
                   type_properties=tp, raw=raw, parent_activity=parent, branch=branch,
                   nesting_depth=depth)

    def r(ref: Any, what: str) -> str:
        return ref_value(ref, warnings, "activity", name, pipeline_name, what)

    if atype == "Copy":
        act.input_datasets = [x for x in (r(i, "input dataset") for i in _list(raw.get("inputs"))) if x]
        act.output_datasets = [x for x in (r(o, "output dataset") for o in _list(raw.get("outputs"))) if x]
    elif atype in DATASET_ACTIVITIES:
        act.dataset = r(tp.get("dataset"), "dataset")
    elif atype == "ExecutePipeline":
        act.child_pipeline = r(tp.get("pipeline"), "child pipeline")
        w = tp.get("waitOnCompletion", True)
        act.wait_on_completion = w if isinstance(w, bool) else True
    elif atype == "ExecuteDataFlow":
        act.dataflow_name = r(tp.get("dataflow") or tp.get("dataFlow"), "data flow")
    if atype in DIRECT_LS_ACTIVITIES or atype.startswith(OPTIONAL_LS_PREFIXES):
        act.linked_service = r(raw.get("linkedServiceName"), "linked service")

    def inner(items: Any, br: str) -> list[Activity]:
        return [parse_activity(x, pipeline_name, warnings, name, br, depth + 1)
                for x in _list(items) if isinstance(x, dict)]

    if atype in ("ForEach", "Until"):
        act.inner.append(("loop", inner(tp.get("activities"), "loop")))
        if atype == "ForEach":
            seq = tp.get("isSequential", False)
            act.is_sequential = seq if isinstance(seq, bool) else str(seq).lower() == "true"
            act.batch_count = tp.get("batchCount")
    elif atype == "IfCondition":
        act.inner.append(("ifTrue", inner(tp.get("ifTrueActivities"), "ifTrue")))
        act.inner.append(("ifFalse", inner(tp.get("ifFalseActivities"), "ifFalse")))
    elif atype == "Switch":
        cases = [c for c in _list(tp.get("cases")) if isinstance(c, dict)]
        act.case_count = len(cases)
        for c in cases:
            br = f"case:{_scalar(c.get('value'))}"
            act.inner.append((br, inner(c.get("activities"), br)))
        act.inner.append(("default", inner(tp.get("defaultActivities"), "default")))
    return act


def parse_pipeline(data: dict[str, Any], label: str, warnings: WarningsLog) -> Pipeline:
    """Parse a pipeline file (Section 6.1)."""
    p = data["properties"]
    name = str(data.get("name") or Path(label).stem)
    folder = _dict(p.get("folder")).get("name", "")
    pl = Pipeline(name=name, folder=str(folder or ""), description=str(p.get("description") or ""),
                  parameters=list(_dict(p.get("parameters")).keys()),
                  variables=list(_dict(p.get("variables")).keys()),
                  concurrency=p.get("concurrency"), source_file=label)
    pl.activities = [parse_activity(a, name, warnings) for a in _list(p.get("activities")) if isinstance(a, dict)]
    return pl


def parse_trigger(data: dict[str, Any], warnings: WarningsLog) -> Trigger:
    """Parse a trigger file (Section 6.8)."""
    p = data["properties"]
    name = str(data.get("name"))
    ttype = str(p.get("type") or "")
    tp = _dict(p.get("typeProperties"))
    tr = Trigger(name=name, type=ttype, runtime_state=str(p.get("runtimeState") or ""))
    refs = []
    if ttype == "TumblingWindowTrigger":
        refs.append(_dict(p.get("pipeline")).get("pipelineReference"))
    else:
        refs.extend(_dict(x).get("pipelineReference") for x in _list(p.get("pipelines")))
    tr.pipelines = [x for x in (ref_value(r, warnings, "trigger", name, what="pipeline") for r in refs) if x]
    if ttype == "ScheduleTrigger":
        rec = _dict(tp.get("recurrence"))
        tr.frequency, tr.interval = _scalar(rec.get("frequency")), _scalar(rec.get("interval"))
        tr.start_time, tr.time_zone = _scalar(rec.get("startTime")), _scalar(rec.get("timeZone"))
        if rec.get("schedule") is not None:
            tr.schedule_details = json.dumps(rec.get("schedule"), separators=(",", ":"), sort_keys=True)
    elif ttype == "TumblingWindowTrigger":
        tr.frequency, tr.interval = _scalar(tp.get("frequency")), _scalar(tp.get("interval"))
        tr.start_time, tr.delay = _scalar(tp.get("startTime")), _scalar(tp.get("delay"))
        tr.max_concurrency = _scalar(tp.get("maxConcurrency"))
    elif ttype in ("BlobEventsTrigger", "CustomEventsTrigger"):
        events = ";".join(_scalar(e) for e in _list(tp.get("events")))
        tr.event_details = (f"beginsWith={_scalar(tp.get('blobPathBeginsWith') or tp.get('subjectBeginsWith'))};"
                            f"endsWith={_scalar(tp.get('blobPathEndsWith') or tp.get('subjectEndsWith'))};"
                            f"events={events}")
    return tr


def load_estate(source: InputSource | Path, warnings: WarningsLog) -> Estate:
    """Load every ADF object from the input source into an Estate."""
    if isinstance(source, (str, Path)):
        source = GitFolderSource(Path(source))
    estate = Estate(input_path=str(getattr(source, "root", "")))
    for obj_type, label, data in source.iter_objects(warnings):
        name = str(data.get("name") or Path(label).stem)
        p = data["properties"]
        try:
            if obj_type == "pipeline":
                estate.pipelines[name] = parse_pipeline(data, label, warnings)
            elif obj_type == "dataset":
                estate.datasets[name] = Dataset(
                    name=name, type=str(p.get("type") or ""),
                    linked_service=ref_value(p.get("linkedServiceName"), warnings, "dataset", name,
                                             what="linked service"),
                    has_parameters=bool(_dict(p.get("parameters"))),
                    type_properties=_dict(p.get("typeProperties")))
            elif obj_type == "linkedService":
                ir = ref_value(p.get("connectVia"), warnings, "linkedService", name, what="integration runtime")
                estate.linked_services[name] = LinkedService(
                    name=name, type=str(p.get("type") or ""), integration_runtime=ir or AUTO_IR,
                    has_parameters=bool(_dict(p.get("parameters"))),
                    uses_key_vault=_has_key_vault(p.get("typeProperties")),
                    type_properties=_dict(p.get("typeProperties")))
            elif obj_type == "integrationRuntime":
                estate.integration_runtimes[name] = IntegrationRuntime(name=name, type=str(p.get("type") or ""))
            elif obj_type == "trigger":
                estate.triggers[name] = parse_trigger(data, warnings)
            elif obj_type == "dataflow":
                tp = _dict(p.get("typeProperties"))
                estate.dataflows[name] = DataFlow(name=name, type=str(p.get("type") or ""),
                                                  source_count=len(_list(tp.get("sources"))),
                                                  sink_count=len(_list(tp.get("sinks"))),
                                                  transformation_count=len(_list(tp.get("transformations"))))
        except Exception as exc:  # noqa: BLE001
            warnings.add("file", label, f"Could not interpret {obj_type}: {exc}")
    estate.folders_scanned = dict(getattr(source, "counts", {}))
    return estate
