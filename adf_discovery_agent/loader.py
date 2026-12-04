"""Reads ADF objects from a Git-format repository (one folder per object type).

loader.py reads an Azure Data Factory Git repository from disk and turns its JSON files into the Python objects (from models.py) that every other part of the agent works with.

Main responsibilities
    - Map each object type to its folder(s) using config/folders.json (or --folders).
    - Read every JSON file in those folders, including subfolders.
    - Parse pipelines, activities (recursively through containers), datasets, linked
      services, integration runtimes, triggers and data flows.
    - Report anything that could not be loaded, so no file is skipped silently:
      unparseable files, wrong object types, duplicates, missing folders and JSON files
      outside the mapped folders.

How it fits in
    This is the first step of a scan. __main__.run_scan() calls load_repo(), then passes
    the returned Repo to resolver.py, inventory.py, fingerprint.py and config_tables.py.

Design note
    Every problem is recorded in the WarningsLog instead of raising an exception, because
    the agent must never stop because of one bad or unexpected file.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from .models import (AUTO_IR, UNRESOLVED, Activity, DataFlow, Dataset, Dependency, IntegrationRuntime,
                     LinkedService, Pipeline, Repo, Trigger)
from .warnings_log import WarningsLog

log = logging.getLogger("adf_discovery_agent")

# Object types the agent loads. These are also the keys of config/folders.json.
OBJECT_TYPES = ["pipeline", "dataset", "linkedService", "trigger", "dataflow", "integrationRuntime"]

# Fallback mapping when folders.json leaves a type out: the standard ADF Git folder names.
DEFAULT_FOLDERS: dict[str, list[str]] = {t: [t] for t in OBJECT_TYPES}
DEFAULT_FOLDERS["ignore"] = ["factory"]
# Last segment of the top-level "type" in ADF Git files, e.g. Microsoft.DataFactory/factories/pipelines.
TYPE_MARKERS = {"pipelines": "pipeline", "datasets": "dataset", "linkedservices": "linkedService",
                "triggers": "trigger", "dataflows": "dataflow", "integrationruntimes": "integrationRuntime"}

# Prefixes that identify a JSON file as an ADF (or Synapse) object.
ADF_TYPE_PREFIXES = ("microsoft.datafactory/factories/", "microsoft.synapse/workspaces/")


def ref_name(value: Any, warnings: WarningsLog, object_type: str, object_name: str,
             pipeline_name: str = "", what: str = "reference") -> Optional[str]:
    """Return a referenceName as a string, None if absent, or UNRESOLVED (with a warning) if not a plain string.

    ADF references look like ``{"referenceName": "DS_X", "type": "DatasetReference"}``.
    The reference name can also be an expression, which cannot be resolved statically.

    Args:
        value: The reference object, or the reference name itself.
        warnings: Log that receives a warning for expression-based references.
        object_type / object_name / pipeline_name: Identify the referring object in the warning.
        what: Short description used in the warning text, for example "dataset reference".

    Returns:
        The referenced name, None when there is no reference, or UNRESOLVED.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        if "referenceName" not in value:
            return None
        value = value["referenceName"]

    # A plain, non-empty string that is not an ADF expression ("@...") is a usable name.
    if isinstance(value, str) and value and not value.startswith("@"):
        return value
    warnings.add(object_type, object_name, f"Unresolved (expression-based) {what}", pipeline_name)
    return UNRESOLVED


def _as_str(value: Any) -> str:
    """Render a scalar or expression value as a short string.

    Expression objects (``{"value": "...", "type": "Expression"}``) become their expression
    text; other objects and lists become compact JSON; None becomes an empty string.
    """
    if value is None:
        return ""
    if isinstance(value, dict) and "value" in value:
        return str(value["value"])
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), sort_keys=True)
    return str(value)


def load_folders_config(path: Optional[str | Path]) -> dict[str, list[str]]:
    """Read a folders.json mapping (object type -> folder paths, plus "ignore"); missing types use defaults.

    Args:
        path: Path to a folders.json file, or None to use the packaged config/folders.json.

    Returns:
        A complete mapping with one list of folder paths per object type, plus "ignore".
        A single string value is accepted and treated as a one-item list.

    Raises:
        SystemExit: If the file is not a JSON object, has unknown keys (for example a typo
            such as "pipelines"), or has values that are not lists of strings. Stopping early
            is safer than scanning with a mapping that silently loads nothing.
    """
    if path is None:
        path = Path(__file__).parent / "config" / "folders.json"
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise SystemExit(f"{path}: folders config must be a JSON object")
    unknown = set(raw) - set(OBJECT_TYPES) - {"ignore"}
    if unknown:
        raise SystemExit(f"{path}: unknown keys {sorted(unknown)}; allowed: {OBJECT_TYPES + ['ignore']}")
    cfg: dict[str, list[str]] = {}
    for key, default in DEFAULT_FOLDERS.items():
        value = raw.get(key, default)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise SystemExit(f"{path}: '{key}' must be a list of folder names")
        cfg[key] = value
    return cfg


def adf_kind(data: Any) -> Optional[str]:
    """Object type from the top-level ADF 'type' marker: an OBJECT_TYPES value, 'other:<x>', or None.

    ADF's Git export writes a top-level "type" such as
    ``Microsoft.DataFactory/factories/pipelines`` into every object file. It is used to spot
    files in the wrong folder and ADF files in folders that are not mapped.

    Returns:
        - An OBJECT_TYPES value for supported object types.
        - "other:<suffix>" for ADF object types the agent does not use (for example
          managedVirtualNetworks).
        - None when the file has no ADF type marker (hand-made or non-ADF JSON).
    """
    t = data.get("type") if isinstance(data, dict) else None
    if not isinstance(t, str) or not t.lower().startswith(ADF_TYPE_PREFIXES):
        return None
    suffix = t.rsplit("/", 1)[-1].lower()
    return TYPE_MARKERS.get(suffix, f"other:{suffix}")


def _find_dir(root: Path, rel: str) -> Optional[Path]:
    """Resolve a folder path under root; falls back to a case-insensitive match per path part.

    The sandbox and most servers use case-sensitive file systems, but exports are often made
    on Windows, where "Dataset" and "dataset" are the same folder. The fallback avoids missing
    a folder only because of letter case.

    Returns:
        The matching folder, or None if no folder matches.
    """
    exact = root / rel
    if exact.is_dir():
        return exact

    # Walk the path one part at a time, matching each part case-insensitively.
    cur = root
    for part in Path(rel).parts:
        matches = [c for c in cur.iterdir() if c.is_dir() and c.name.lower() == part.lower()] \
            if cur.is_dir() else []
        if not matches:
            return None
        cur = matches[0]
    log.info("Folder '%s' matched case-insensitively as '%s'", rel, cur.relative_to(root))
    return cur


def _rel(path: Path, root: Path) -> str:
    """Path relative to root for messages (POSIX style).

    Returns "(repository root)" for the root itself, and the absolute path if the path is
    not under root.
    """
    try:
        r = path.relative_to(root).as_posix()
    except ValueError:
        return str(path)
    return r if r != "." else "(repository root)"


def _json_files(folder: Path) -> list[Path]:
    """All .json files in a folder and its subfolders, skipping hidden folders.

    Hidden folders (for example .git) are skipped because they never contain ADF objects.
    The result is sorted so scans are repeatable.
    """
    return sorted(f for f in folder.rglob("*") if f.is_file() and f.suffix.lower() == ".json"
                  and not any(p.startswith(".") for p in f.relative_to(folder).parts[:-1]))


def _read_type(root: Path, obj_type: str, cfg: dict[str, list[str]], warnings: WarningsLog,
               repo: Repo, used_dirs: list[Path]) -> list[tuple[Path, dict[str, Any]]]:
    """Read every JSON file of one object type from its mapped folders (recursively).

    Args:
        root: Repository root.
        obj_type: One of OBJECT_TYPES.
        cfg: Folder mapping from load_folders_config().
        warnings: Receives a warning for every file that is not loaded.
        repo: Its ``coverage[obj_type]`` entry is filled in (folders used, missing, loaded, skipped).
        used_dirs: Appended with each folder found, so _scan_unmapped() does not report it again.

    Returns:
        (file path, parsed JSON) pairs for valid, uniquely named objects of this type.
    """
    cov = {"folders": [], "missing": [], "loaded": 0, "skipped": 0}
    repo.coverage[obj_type] = cov
    out, seen = [], set()
    for rel in cfg.get(obj_type, []):
        folder = _find_dir(root, rel)
        if folder is None:
            cov["missing"].append(rel)
            log.info("Folder '%s' (mapped to %s) not found", rel, obj_type)
            continue
        used_dirs.append(folder.resolve())
        cov["folders"].append(_rel(folder, root))
        for f in _json_files(folder):
            # The same file can be reached twice when mapped folders overlap; read it once.
            if f.resolve() in seen:
                continue
            seen.add(f.resolve())
            where = _rel(f, root)
            try:
                data = json.loads(f.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                warnings.add("file", where, f"Could not parse JSON file: {exc}")
                cov["skipped"] += 1
                continue

            # Every ADF object file has a top-level name and properties object.
            if not isinstance(data, dict) or not isinstance(data.get("name"), str) or \
                    not isinstance(data.get("properties"), dict):
                warnings.add("file", where, "File has no top-level 'name' and 'properties'")
                cov["skipped"] += 1
                continue

            # A file whose ADF type marker disagrees with the folder would be parsed as the
            # wrong object type, so it is skipped with a warning instead.
            kind = adf_kind(data)
            if kind is not None and kind != obj_type:
                warnings.add("file", where, f"File is a '{kind}' object but sits in a folder mapped to "
                             f"'{obj_type}'; not loaded. Check folders.json (--folders).")
                cov["skipped"] += 1
                continue
            out.append((f, data))

    # ADF references objects by name, so two files with the same name cannot both be used.
    # The first one (in sorted order) wins.
    names: dict[str, Path] = {}
    unique = []
    for f, d in out:
        if d["name"] in names:
            warnings.add("file", _rel(f, root), f"Duplicate {obj_type} name '{d['name']}' (also in "
                         f"{_rel(names[d['name']], root)}); this file was not loaded")
            cov["skipped"] += 1
            continue
        names[d["name"]] = f
        unique.append((f, d))
    cov["loaded"] = len(unique)
    return unique


def _scan_unmapped(root: Path, cfg: dict[str, list[str]], used_dirs: list[Path], exclude: list[Path],
                   warnings: WarningsLog, repo: Repo) -> None:
    """Report JSON files outside the mapped folders, so nothing is skipped silently.

    Walks the whole repository except mapped folders, ignored names, hidden folders and the
    excluded paths, and groups the JSON files it finds by folder and object type. Each group
    becomes one warning:
        - Supported ADF objects: a hint telling the user which folders.json entry to add.
          They are not loaded automatically, so the user stays in control of the scan.
        - Other ADF object types: reported as not used by the agent.
        - Non-ADF JSON: listed by name, with a hint to add them to "ignore".

    Side effects:
        Adds warnings and sets ``repo.coverage["unmapped"]`` to the number of files found.
    """
    ignore = {i.strip("/").lower() for i in cfg.get("ignore", [])}
    blocked = set(used_dirs) | {p.resolve() for p in exclude}
    groups: dict[tuple[str, str], list[str]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)

        # Prune folders in place so os.walk does not descend into them.
        # Ignore entries match either a plain name at any depth or a path relative to the root.
        keep = []
        for name in sorted(dirnames):
            sub = d / name
            relname = sub.relative_to(root).as_posix().lower()
            if name.startswith(".") or name.lower() in ignore or relname in ignore or sub.resolve() in blocked:
                continue
            keep.append(name)
        dirnames[:] = keep

        for fn in sorted(filenames):
            f = d / fn
            relname = f.relative_to(root).as_posix().lower()
            if f.suffix.lower() != ".json" or fn.lower() in ignore or relname in ignore:
                continue
            try:
                kind = adf_kind(json.loads(f.read_text(encoding="utf-8-sig"))) or "non-ADF"
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                kind = "non-ADF"
            groups.setdefault((_rel(d, root), kind), []).append(fn)

    # One warning per (folder, kind) group keeps warnings.csv readable for large repos.
    total = 0
    for (folder, kind), files in sorted(groups.items()):
        total += len(files)
        n = len(files)
        if kind in OBJECT_TYPES:
            target = folder if folder != "(repository root)" else "."
            msg = (f"Folder contains {n} {kind} file(s) that were not loaded because the folder is not mapped; "
                   f"add \"{target}\" to \"{kind}\" in folders.json (--folders)")
        elif kind.startswith("other:"):
            msg = (f"Folder contains {n} ADF '{kind[6:]}' file(s); this object type is not used by the agent "
                   "and was not loaded")
        else:
            shown = ", ".join(files[:5]) + (", ..." if n > 5 else "")
            msg = (f"Folder contains {n} JSON file(s) that are not ADF objects and were not loaded: {shown}. "
                   "Add them to \"ignore\" in folders.json to silence this warning")
        warnings.add("file", folder, msg)
    repo.coverage["unmapped"] = total


def _missing_folder_warnings(repo: Repo, warnings: WarningsLog) -> None:
    """Warn when a needed object folder was not found (pipeline always; others only when referenced).

    Many factories genuinely have no triggers, data flows or integration runtimes, so a
    missing folder is only a problem when something refers to that object type. Warning in
    every case would bury real problems in noise.

    Must run after all object types are loaded, because the checks look at pipelines,
    datasets and linked services.
    """
    def none_found(t: str) -> bool:
        """True if none of the folders mapped to type t exist."""
        return not repo.coverage[t]["folders"]

    def hint(t: str) -> str:
        """Common warning text naming the folders that were looked for."""
        tried = ", ".join(repo.coverage[t]["missing"]) or "(none configured)"
        return f"No {t} folder found (looked for: {tried}); check folders.json (--folders)"

    acts = [a for p in repo.pipelines.values() for a in iter_activities(p.activities)]

    # Without pipelines every report is empty, so this is always worth a warning.
    if none_found("pipeline"):
        warnings.add("file", "pipeline", hint("pipeline") + "; no pipelines were loaded")

    # The remaining checks only warn when the loaded objects actually reference the type.
    if none_found("dataset") and any(a.raw.get("inputs") or a.raw.get("outputs") or
                                     a.type_properties.get("dataset") for a in acts):
        warnings.add("file", "dataset", hint("dataset") + ", but activities reference datasets")
    if none_found("linkedService") and (repo.datasets or any(a.raw.get("linkedServiceName") for a in acts)):
        warnings.add("file", "linkedService", hint("linkedService") + ", but objects reference linked services")
    if none_found("dataflow") and any(a.type == "ExecuteDataFlow" for a in acts):
        warnings.add("file", "dataflow", hint("dataflow") + ", but ExecuteDataFlow activities exist")
    if none_found("integrationRuntime") and any(ls.integration_runtime != AUTO_IR
                                                for ls in repo.linked_services.values()):
        warnings.add("file", "integrationRuntime",
                     hint("integrationRuntime") + ", but linked services reference integration runtimes")

    # Triggers are never referenced by other objects, so a missing folder is only logged.
    if none_found("trigger"):
        log.info("No trigger folder found; treating as zero triggers")


def _uses_key_vault(obj: Any) -> bool:
    """True if any nested object has type AzureKeyVaultSecret.

    Searches recursively, because Key Vault references can appear at any depth inside a
    linked service's typeProperties (for example a password or connection string).
    """
    if isinstance(obj, dict):
        if obj.get("type") == "AzureKeyVaultSecret":
            return True
        return any(_uses_key_vault(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_uses_key_vault(v) for v in obj)
    return False


def parse_activities(items: Any, pipeline_name: str, warnings: WarningsLog, parent: str = "",
                     branch: str = "", depth: int = 0) -> list[Activity]:
    """Parse an activity list recursively, including container inner lists.

    Args:
        items: The JSON activity list (anything else returns an empty list).
        pipeline_name: Owning pipeline, stored on each activity and used in warnings.
        warnings: Receives a warning for every activity that cannot be parsed.
        parent: Name of the container activity that holds this list ("" for top level).
        branch: Branch of the container (loop, ifTrue, ifFalse, case:<value>, default).
        depth: Nesting depth of this list (0 for top level).

    Returns:
        The parsed activities in JSON order. Bad entries are skipped with a warning.
    """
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
    """Parse one activity dict.

    Reads the common fields (dependencies, policy, state) and, for container activities,
    recursively parses their inner activity lists (spec Section 6.3).

    Returns:
        The parsed Activity. References to datasets and linked services are resolved
        later by resolver.py.
    """
    tp = raw.get("typeProperties") if isinstance(raw.get("typeProperties"), dict) else {}
    policy = raw.get("policy") if isinstance(raw.get("policy"), dict) else {}

    # A dependency without conditions is treated as "Succeeded", which is ADF's default.
    deps = []
    for d in raw.get("dependsOn") or []:
        if isinstance(d, dict) and isinstance(d.get("activity"), str):
            conds = [c for c in d.get("dependencyConditions") or [] if isinstance(c, str)] or ["Succeeded"]
            deps.append(Dependency(d["activity"], conds))

    # Deactivated activities: missing onInactiveMarkAs means "Succeeded" in ADF.
    # Active activities leave on_inactive_mark_as empty, as the output contract requires.
    state = raw.get("state") or "Active"
    act = Activity(
        name=str(raw.get("name", "")), type=str(raw.get("type", "")), pipeline_name=pipeline_name,
        depends_on=deps, timeout=_as_str(policy.get("timeout")), retry=_as_str(policy.get("retry")),
        state=state, on_inactive_mark_as=(raw.get("onInactiveMarkAs") or "Succeeded") if state == "Inactive" else "",
        type_properties=tp, raw=raw, parent=parent, branch=branch, nesting_depth=depth)

    # Containers: parse each inner activity list with the branch name required by the spec.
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

        # The default branch is always added (possibly empty) so fingerprints show "default: ".
        act.inner.append(("default", parse_activities(tp.get("defaultActivities"), pipeline_name, warnings,
                                                      act.name, "default", kids)))
    return act


def iter_activities(activities: list[Activity]):
    """Yield every activity in a list, depth-first, including nested ones.

    A container is yielded before its inner activities.
    """
    for a in activities:
        yield a
        for _, inner in a.inner:
            yield from iter_activities(inner)


def iter_activity_lists(activities: list[Activity]):
    """Yield every activity list (the given one and all inner lists).

    Used where sibling context matters, for example finding the ForEach that consumes a
    Lookup in the same list (config_tables.py).
    """
    yield activities
    for a in activities:
        for _, inner in a.inner:
            yield from iter_activity_lists(inner)


def load_repo(root: str | Path, warnings: WarningsLog, folders: Optional[dict[str, list[str]]] = None,
              exclude: Optional[list[Path]] = None) -> Repo:
    """Load all supported object folders from an ADF Git repository root.

    folders: object type -> folder paths (see config/folders.json); defaults to the standard ADF names.
    exclude: extra paths not to report as unmapped (for example the output folder).

    Args:
        root: Repository root (the folder that contains pipeline/, dataset/, ...).
        warnings: Receives every loading problem.
        folders: Mapping from load_folders_config(); None loads the packaged default.
        exclude: Extra paths to leave out of the unmapped-file check.

    Returns:
        A Repo with all parsed objects and ``coverage`` statistics for the console summary.
    """
    root = Path(root)
    repo = Repo(root=str(root))
    cfg = folders or load_folders_config(None)
    used: list[Path] = []

    def read(t: str) -> list[tuple[Path, dict[str, Any]]]:
        """Read all files of object type t, recording the folders used."""
        return _read_type(root, t, cfg, warnings, repo, used)

    # Pipelines: a parse error in one pipeline is recorded and the scan continues.
    for f, d in read("pipeline"):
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

    for f, d in read("dataset"):
        p = d["properties"]
        ls = ref_name(p.get("linkedServiceName"), warnings, "dataset", d["name"], what="linked service reference")
        repo.datasets[d["name"]] = Dataset(
            name=d["name"], type=str(p.get("type", "")), linked_service=ls, has_parameters=bool(p.get("parameters")),
            type_properties=p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {})

    # Linked services: a missing connectVia means ADF's implicit AutoResolveIntegrationRuntime.
    for f, d in read("linkedService"):
        p = d["properties"]
        ir = ref_name(p.get("connectVia"), warnings, "linkedService", d["name"], what="integration runtime") or AUTO_IR
        tp = p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {}
        repo.linked_services[d["name"]] = LinkedService(
            name=d["name"], type=str(p.get("type", "")), integration_runtime=ir,
            has_parameters=bool(p.get("parameters")), uses_key_vault=_uses_key_vault(tp), type_properties=tp)

    for f, d in read("integrationRuntime"):
        repo.integration_runtimes[d["name"]] = IntegrationRuntime(d["name"], str(d["properties"].get("type", "")))
    for f, d in read("trigger"):
        repo.triggers[d["name"]] = _parse_trigger(d, warnings)
    for f, d in read("dataflow"):
        p = d["properties"]
        tp = p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {}
        repo.dataflows[d["name"]] = DataFlow(
            d["name"], str(p.get("type", "")), len(tp.get("sources") or []), len(tp.get("sinks") or []),
            len(tp.get("transformations") or []))

    # Coverage checks run last, once every object type has been loaded.
    # The agent's own package folder is excluded so its config JSON files are not reported.
    _missing_folder_warnings(repo, warnings)
    pkg = Path(__file__).resolve().parent
    _scan_unmapped(root, cfg, used, [pkg] + list(exclude or []), warnings, repo)
    return repo


def _parse_trigger(d: dict[str, Any], warnings: WarningsLog) -> Trigger:
    """Parse one trigger file into the trigger_inventory.csv fields.

    Args:
        d: Parsed trigger JSON.
        warnings: Receives warnings for expression-based pipeline references.

    Returns:
        A Trigger with its started pipelines (sorted, unique) and type-specific schedule
        or event details.
    """
    p = d["properties"]
    tp = p.get("typeProperties") if isinstance(p.get("typeProperties"), dict) else {}
    t = Trigger(name=d["name"], type=str(p.get("type", "")), runtime_state=str(p.get("runtimeState") or ""))

    # Tumbling window triggers start one pipeline ("pipeline"); other types list several ("pipelines").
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

    # Schedule details live in different places for each trigger type.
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
