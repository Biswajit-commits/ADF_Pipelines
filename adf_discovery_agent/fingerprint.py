"""Short labels, dependency levels, structural fingerprints and pattern candidates.

fingerprint.py reduces each ADF pipeline to a short "fingerprint" of its structure.

It then groups pipelines with the same fingerprint into patterns, so you can see how many pipelines share one shape and could be converted the same way. 

How a fingerprint is built (spec Section 8.4)
    1. Label each activity with a short, name-free label such as Lookup(db) or StoredProc.
    2. Add a prefix such as (onFail) for non-Succeeded dependencies.
    3. Assign each activity a dependency level within its own activity list.
    4. Fill container labels with the fingerprint of their inner lists, e.g. ForEach[Copy(file->db)].
    5. Sort labels within a level and join: " + " within a level, " > " between levels.
    6. The fingerprint ID is the first 10 hex characters of the MD5 of the text.

Example
    Lookup(db) > ForEach[Copy(file->db)] > StoredProc > (onFail)Web + StoredProc

Because names, tables and values are never part of the text, renaming or re-pointing a
pipeline does not change its fingerprint, while changing its structure does.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any

from .loader import iter_activities
from .models import Activity, Pipeline
from .warnings_log import WarningsLog

# Dependency condition -> fingerprint prefix. "Succeeded" is the normal path and gets no prefix.
CONDITION_PREFIX = {"Failed": "onFail", "Completed": "onDone", "Skipped": "onSkip"}

# Activity types that hold inner activity lists.
CONTAINERS = {"ForEach", "Until", "IfCondition", "Switch"}


def short_label(act: Activity, labels: dict[str, str], warnings: WarningsLog | None = None) -> str:
    """Short label of an activity without nested content (Section 8.2).

    Args:
        act: A resolved activity (its source and sink categories are used in the label).
        labels: Mapping from config/labels.json; templates may contain {source} and {sink}.
        warnings: If given, an unknown activity type is reported. Fingerprinting passes None
            so the same warning is not raised twice.

    Returns:
        For example "Copy(file->db)", "ForEachSeq" or "Other(<type>)" for unknown types.
    """
    # A sequential ForEach behaves differently from a parallel one, so it gets its own label.
    if act.type == "ForEach" and act.is_sequential:
        return labels.get("ForEach.sequential", "ForEachSeq")
    template = labels.get(act.type)
    if template is None:
        if warnings is not None:
            warnings.add("activity", act.name, f"Unknown activity type '{act.type}'", act.pipeline_name)
        return f"Other({act.type})"
    return template.format(source=act.source_category or "unknown", sink=act.sink_category or "unknown")


def is_other_label(act: Activity, labels: dict[str, str]) -> bool:
    """True if the activity type has no configured label (it would be shown as Other(<type>))."""
    return act.type not in labels


def dependency_prefix(act: Activity) -> str:
    """Prefix such as (onFail) or (onFail,onSkip) for non-Succeeded dependency conditions.

    The distinct mapped conditions across all dependencies are sorted and joined with ",".
    Returns an empty string when every condition is Succeeded or there are no dependencies.
    """
    mapped = {CONDITION_PREFIX[c] for d in act.depends_on for c in d.conditions if c in CONDITION_PREFIX}
    return f"({','.join(sorted(mapped))})" if mapped else ""


def assign_levels(acts: list[Activity], warnings: WarningsLog, pipeline_name: str) -> None:
    """Assign dependency levels within one activity list, recursively for inner lists (Section 8.4 Step 3).

    Rules:
        - An activity with no dependencies is level 0.
        - Otherwise its level is 1 + the highest level of the activities it depends on.
        - Dependencies on activities outside this list are ignored with a warning, because
          ADF only allows dependencies within the same list.
        - Activities in a cycle are placed together at the next free level, with a warning.

    Side effects:
        Sets ``level`` on every activity in the list and in all inner lists.
    """
    names = {a.name for a in acts}

    # Work with list positions instead of names, so the algorithm does not depend on naming.
    deps: dict[int, list[int]] = {}
    index = {a.name: i for i, a in enumerate(acts)}
    for i, a in enumerate(acts):
        deps[i] = []
        for d in a.depends_on:
            if d.activity in names:
                deps[i].append(index[d.activity])
            else:
                warnings.add("activity", a.name, f"Dependency on unknown activity '{d.activity}' ignored",
                             pipeline_name)

    # Repeatedly place every activity whose dependencies already have a level (a
    # topological ordering). If no activity is ready, the rest are blocked by a cycle.
    level: dict[int, int] = {}
    remaining = set(range(len(acts)))
    while remaining:
        ready = [i for i in remaining if all(j in level for j in deps[i])]
        if ready:
            for i in ready:
                level[i] = 1 + max((level[j] for j in deps[i]), default=-1)
                remaining.discard(i)
            continue
        # Cycle: activities in a cycle (strongly connected) go to the next free level.
        # Activities that only depend on the cycle are then placed in later rounds.
        cyc = _cycle_members(remaining, deps)
        nxt = 1 + max(level.values(), default=-1)
        for i in cyc:
            level[i] = nxt
            remaining.discard(i)
        warnings.add("pipeline", pipeline_name, "Dependency cycle between activities: "
                     + ", ".join(sorted(acts[i].name for i in cyc)), pipeline_name)

    # Store the levels and recurse into containers; each inner list has its own levels.
    for i, a in enumerate(acts):
        a.level = level[i]
        for _, inner in a.inner:
            assign_levels(inner, warnings, pipeline_name)


def _cycle_members(remaining: set[int], deps: dict[int, list[int]]) -> set[int]:
    """Nodes among the remaining ones that lie on a cycle (falls back to all remaining).

    For each remaining node, a depth-first search follows its dependencies; reaching the
    start node again means it is on a cycle.

    Args:
        remaining: Positions not yet given a level.
        deps: Position -> positions it depends on.
    """
    members = set()
    for start in remaining:
        stack, seen = [j for j in deps[start] if j in remaining], set()
        while stack:
            n = stack.pop()
            if n == start:
                members.add(start)
                break
            if n not in seen:
                seen.add(n)
                stack.extend(j for j in deps[n] if j in remaining)

    # The fallback guarantees progress, so assign_levels() can never loop forever.
    return members or set(remaining)


def list_fingerprint(acts: list[Activity], labels: dict[str, str]) -> str:
    """Fingerprint text of one activity list (Steps 2, 4 and 5). Levels must be assigned.

    Labels are sorted alphabetically within a level, so the order of activities in the
    JSON file does not affect the result. An empty list returns an empty string.
    """
    by_level: dict[int, list[str]] = defaultdict(list)
    for a in acts:
        by_level[a.level].append(dependency_prefix(a) + activity_body(a, labels))
    return " > ".join(" + ".join(sorted(by_level[lv])) for lv in sorted(by_level))


def activity_body(a: Activity, labels: dict[str, str]) -> str:
    """Label of an activity including the fingerprint of nested content for containers.

    Container formats:
        ForEach[...] / ForEachSeq[...] / Until[...]
        If[T: <true branch> | F: <false branch>]   (empty branches stay empty)
        Switch[<case1> | <case2> || default: <default>]
    """
    base = short_label(a, labels)
    inner = {br: list_fingerprint(lst, labels) for br, lst in a.inner}
    if a.type in ("ForEach", "Until"):
        return f"{base}[{inner.get('loop', '')}]"
    if a.type == "IfCondition":
        return f"{base}[T: {inner.get('ifTrue', '')} | F: {inner.get('ifFalse', '')}]"
    if a.type == "Switch":
        # Case values are names, not structure: drop them and sort the case texts so that
        # reordering or renaming cases does not change the fingerprint.
        cases = sorted(v for k, v in inner.items() if k.startswith("case:"))
        return f"{base}[{' | '.join(cases)} || default: {inner.get('default', '')}]"
    return base


def pipeline_fingerprint(pl: Pipeline, labels: dict[str, str]) -> tuple[str, str]:
    """Return (fingerprint_id, fingerprint_text) of a pipeline.

    A pipeline with no activities gets the text "EMPTY". The text is forced to plain ASCII
    (as the spec requires), so the MD5-based ID is stable across platforms.
    """
    text = list_fingerprint(pl.activities, labels) or "EMPTY"
    text = text.encode("ascii", "replace").decode("ascii")
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10], text


def max_nesting_depth(pl: Pipeline) -> int:
    """0 if no containers; otherwise the deepest container nesting.

    A container at the top level counts as depth 1; a container inside it as depth 2, and so on.
    """
    return max((a.nesting_depth + 1 for a in iter_activities(pl.activities) if a.type in CONTAINERS), default=0)


def build_fingerprints(pipelines: list[Pipeline], labels: dict[str, str],
                       onprem: dict[str, bool]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build pipeline_fingerprints rows and pattern_candidates rows.

    Args:
        pipelines: All pipelines, with dependency levels assigned.
        labels: Activity type labels.
        onprem: Pipeline name -> uses_onprem, used for uses_onprem_count.

    Returns:
        (fingerprint rows, pattern rows). Patterns are sorted by pipeline count (descending),
        then fingerprint text, and ranked from 1.
    """
    fp_rows = []
    for pl in sorted(pipelines, key=lambda p: p.name):
        fid, text = pipeline_fingerprint(pl, labels)
        fp_rows.append({"pipeline_name": pl.name, "fingerprint_id": fid, "fingerprint_text": text,
                        "activity_count": sum(1 for _ in iter_activities(pl.activities)),
                        "max_nesting_depth": max_nesting_depth(pl)})

    # Group pipelines that share a fingerprint into pattern candidates.
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in fp_rows:
        groups[r["fingerprint_id"]].append(r)
    total = len(fp_rows) or 1  # avoids division by zero for an empty repository
    ordered = sorted(groups.values(), key=lambda g: (-len(g), g[0]["fingerprint_text"]))

    # cumulative_percent is the running total of the rounded percentages, rounded again so
    # floating-point noise (e.g. 44.900000001) never reaches the reports.
    patterns, cumulative = [], 0.0
    for rank, g in enumerate(ordered, 1):
        pct = round(100.0 * len(g) / total, 1)
        cumulative = round(cumulative + pct, 1)
        names = sorted(r["pipeline_name"] for r in g)
        patterns.append({"rank": rank, "fingerprint_id": g[0]["fingerprint_id"],
                         "fingerprint_text": g[0]["fingerprint_text"], "pipeline_count": len(g),
                         "percent_of_pipelines": pct, "cumulative_percent": cumulative,
                         "example_pipelines": names[:5],
                         "uses_onprem_count": sum(1 for n in names if onprem.get(n))})
    return fp_rows, patterns
