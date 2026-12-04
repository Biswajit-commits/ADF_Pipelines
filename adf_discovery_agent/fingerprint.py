"""Short labels, dependency levels, structural fingerprints and pattern candidates.

fingerprint.py reduces each ADF pipeline to a short "fingerprint" of its structure.

It then groups pipelines with the same fingerprint into patterns, so you can see how many pipelines share one shape and could be converted the same way. 

"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any

from .loader import iter_activities
from .models import Activity, Pipeline
from .warnings_log import WarningsLog

CONDITION_PREFIX = {"Failed": "onFail", "Completed": "onDone", "Skipped": "onSkip"}
CONTAINERS = {"ForEach", "Until", "IfCondition", "Switch"}


def short_label(act: Activity, labels: dict[str, str], warnings: WarningsLog | None = None) -> str:
    """Short label of an activity without nested content (Section 8.2)."""
    if act.type == "ForEach" and act.is_sequential:
        return labels.get("ForEach.sequential", "ForEachSeq")
    template = labels.get(act.type)
    if template is None:
        if warnings is not None:
            warnings.add("activity", act.name, f"Unknown activity type '{act.type}'", act.pipeline_name)
        return f"Other({act.type})"
    return template.format(source=act.source_category or "unknown", sink=act.sink_category or "unknown")


def is_other_label(act: Activity, labels: dict[str, str]) -> bool:
    """True if the activity type has no configured label."""
    return act.type not in labels


def dependency_prefix(act: Activity) -> str:
    """Prefix such as (onFail) or (onFail,onSkip) for non-Succeeded dependency conditions."""
    mapped = {CONDITION_PREFIX[c] for d in act.depends_on for c in d.conditions if c in CONDITION_PREFIX}
    return f"({','.join(sorted(mapped))})" if mapped else ""


def assign_levels(acts: list[Activity], warnings: WarningsLog, pipeline_name: str) -> None:
    """Assign dependency levels within one activity list, recursively for inner lists (Section 8.4 Step 3)."""
    names = {a.name for a in acts}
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
        cyc = _cycle_members(remaining, deps)
        nxt = 1 + max(level.values(), default=-1)
        for i in cyc:
            level[i] = nxt
            remaining.discard(i)
        warnings.add("pipeline", pipeline_name, "Dependency cycle between activities: "
                     + ", ".join(sorted(acts[i].name for i in cyc)), pipeline_name)
    for i, a in enumerate(acts):
        a.level = level[i]
        for _, inner in a.inner:
            assign_levels(inner, warnings, pipeline_name)


def _cycle_members(remaining: set[int], deps: dict[int, list[int]]) -> set[int]:
    """Nodes among the remaining ones that lie on a cycle (falls back to all remaining)."""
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
    return members or set(remaining)


def list_fingerprint(acts: list[Activity], labels: dict[str, str]) -> str:
    """Fingerprint text of one activity list (Steps 2, 4 and 5). Levels must be assigned."""
    by_level: dict[int, list[str]] = defaultdict(list)
    for a in acts:
        by_level[a.level].append(dependency_prefix(a) + activity_body(a, labels))
    return " > ".join(" + ".join(sorted(by_level[lv])) for lv in sorted(by_level))


def activity_body(a: Activity, labels: dict[str, str]) -> str:
    """Label of an activity including the fingerprint of nested content for containers."""
    base = short_label(a, labels)
    inner = {br: list_fingerprint(lst, labels) for br, lst in a.inner}
    if a.type in ("ForEach", "Until"):
        return f"{base}[{inner.get('loop', '')}]"
    if a.type == "IfCondition":
        return f"{base}[T: {inner.get('ifTrue', '')} | F: {inner.get('ifFalse', '')}]"
    if a.type == "Switch":
        cases = sorted(v for k, v in inner.items() if k.startswith("case:"))
        return f"{base}[{' | '.join(cases)} || default: {inner.get('default', '')}]"
    return base


def pipeline_fingerprint(pl: Pipeline, labels: dict[str, str]) -> tuple[str, str]:
    """Return (fingerprint_id, fingerprint_text) of a pipeline."""
    text = list_fingerprint(pl.activities, labels) or "EMPTY"
    text = text.encode("ascii", "replace").decode("ascii")
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10], text


def max_nesting_depth(pl: Pipeline) -> int:
    """0 if no containers; otherwise the deepest container nesting."""
    return max((a.nesting_depth + 1 for a in iter_activities(pl.activities) if a.type in CONTAINERS), default=0)


def build_fingerprints(pipelines: list[Pipeline], labels: dict[str, str],
                       onprem: dict[str, bool]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build pipeline_fingerprints rows and pattern_candidates rows."""
    fp_rows = []
    for pl in sorted(pipelines, key=lambda p: p.name):
        fid, text = pipeline_fingerprint(pl, labels)
        fp_rows.append({"pipeline_name": pl.name, "fingerprint_id": fid, "fingerprint_text": text,
                        "activity_count": sum(1 for _ in iter_activities(pl.activities)),
                        "max_nesting_depth": max_nesting_depth(pl)})
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in fp_rows:
        groups[r["fingerprint_id"]].append(r)
    total = len(fp_rows) or 1
    ordered = sorted(groups.values(), key=lambda g: (-len(g), g[0]["fingerprint_text"]))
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
