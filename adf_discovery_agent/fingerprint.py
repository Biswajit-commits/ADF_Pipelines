"""Structural fingerprints (Section 8) and pattern candidates (Section 8.5)."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field

from .models import Activity, Estate, Pipeline
from .warnings_log import WarningsLog

CONDITION_PREFIX = {"Failed": "onFail", "Completed": "onDone", "Skipped": "onSkip"}
CATEGORY_LABELS = {"Lookup", "GetMetadata", "Delete"}


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode("ascii")


class Fingerprinter:
    """Builds labels, levels and fingerprint text for pipelines."""

    def __init__(self, labels: dict[str, str], warnings: WarningsLog) -> None:
        self.labels = labels
        self.warnings = warnings

    # Step 2 -------------------------------------------------------------------
    def base_label(self, act: Activity) -> str:
        """Short label without nested content (used in activity_inventory.csv)."""
        label = self.labels.get(act.type)
        if label is None:
            self.warnings.add("activity", act.name, f"Unknown activity type '{act.type}'", act.pipeline_name)
            return _ascii(f"Other({act.type})")
        if act.type == "Copy":
            return f"{label}({act.source_category or 'unknown'}->{act.sink_category or 'unknown'})"
        if act.type in CATEGORY_LABELS:
            return f"{label}({act.source_category or 'unknown'})"
        if act.type == "ForEach" and act.is_sequential:
            return f"{label}Seq"
        return _ascii(label)

    @staticmethod
    def dependency_prefix(act: Activity) -> str:
        """Prefix such as (onFail) or (onDone,onSkip); empty when all conditions are Succeeded."""
        mapped = {CONDITION_PREFIX[c] for d in act.depends_on for c in d.conditions if c in CONDITION_PREFIX}
        return f"({','.join(sorted(mapped))})" if mapped else ""

    # Step 3 -------------------------------------------------------------------
    def assign_levels(self, acts: list[Activity], pipeline_name: str) -> None:
        """Set act.level within one activity list (longest dependency path, cycles handled)."""
        names = {a.name for a in acts}
        deps: dict[str, set[str]] = {}
        for a in acts:
            valid = set()
            for d in a.depends_on:
                if d.activity in names:
                    valid.add(d.activity)
                else:
                    self.warnings.add("activity", a.name,
                                      f"Dependency on unknown activity '{d.activity}' (ignored)", pipeline_name)
            deps[a.name] = valid
        level: dict[str, int] = {}
        remaining = [a.name for a in acts]
        while remaining:
            progress = False
            for n in list(remaining):
                if all(d in level for d in deps[n]):
                    level[n] = 1 + max((level[d] for d in deps[n]), default=-1)
                    remaining.remove(n)
                    progress = True
            if progress:
                continue
            # Stuck: a cycle exists. Place the source cycle(s) at the next free level.
            cyc = self._source_cycles(remaining, deps)
            nxt = 1 + max(level.values(), default=-1)
            for n in cyc:
                level[n] = nxt
                remaining.remove(n)
            self.warnings.add("pipeline", pipeline_name,
                              f"Dependency cycle detected among: {', '.join(sorted(cyc))}", pipeline_name)
        for a in acts:
            a.level = level[a.name]

    @staticmethod
    def _source_cycles(remaining: list[str], deps: dict[str, set[str]]) -> list[str]:
        """Strongly connected components (size>1 or self-loop) with no pending deps outside themselves."""
        rem = set(remaining)
        index: dict[str, int] = {}
        low: dict[str, int] = {}
        stack: list[str] = []
        on: set[str] = set()
        comps: list[set[str]] = []
        counter = [0]

        def strong(v: str) -> None:
            index[v] = low[v] = counter[0]
            counter[0] += 1
            stack.append(v)
            on.add(v)
            for w in deps[v] & rem:
                if w not in index:
                    strong(w)
                    low[v] = min(low[v], low[w])
                elif w in on:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                comp = set()
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.add(w)
                    if w == v:
                        break
                comps.append(comp)

        for v in sorted(rem):
            if v not in index:
                strong(v)
        out: list[str] = []
        for c in comps:
            is_cycle = len(c) > 1 or any(v in deps[v] for v in c)
            outside = set().union(*(deps[v] for v in c)) & rem - c
            if is_cycle and not outside:
                out.extend(sorted(c))
        return out or sorted(rem)

    # Steps 4-5 ----------------------------------------------------------------
    def list_text(self, acts: list[Activity], pipeline_name: str) -> str:
        """Fingerprint text for one activity list (empty string when the list is empty)."""
        if not acts:
            return ""
        self.assign_levels(acts, pipeline_name)
        by_level: dict[int, list[str]] = defaultdict(list)
        for a in acts:
            a.short_label = self.base_label(a)
            a.dependency_prefix = self.dependency_prefix(a)
            by_level[a.level].append(a.dependency_prefix + self.container_text(a, pipeline_name))
        return " > ".join(" + ".join(sorted(by_level[lv])) for lv in sorted(by_level))

    def container_text(self, act: Activity, pipeline_name: str) -> str:
        """Label with nested content filled in for containers (Step 4)."""
        base = act.short_label
        if not act.is_container:
            return base
        branches = {br: self.list_text(inner, pipeline_name) for br, inner in act.inner}
        if act.type in ("ForEach", "Until"):
            return f"{base}[{branches.get('loop', '')}]"
        if act.type == "IfCondition":
            return f"{base}[T: {branches.get('ifTrue', '')} | F: {branches.get('ifFalse', '')}]"
        cases = sorted(v for k, v in branches.items() if k.startswith("case:"))
        return f"{base}[{' | '.join(cases)} || default: {branches.get('default', '')}]"

    def pipeline_text(self, pl: Pipeline) -> str:
        """Fingerprint text for a pipeline; EMPTY when it has no activities."""
        return _ascii(self.list_text(pl.activities, pl.name)) or "EMPTY"


def fingerprint_id(text: str) -> str:
    """First 10 hex characters of the MD5 of the UTF-8 fingerprint text."""
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10]


def max_nesting_depth(pl: Pipeline) -> int:
    """0 with no containers; 1 if containers hold no containers; and so on."""
    return max((a.nesting_depth + 1 for a in pl.all_activities() if a.is_container), default=0)


@dataclass
class FingerprintResult:
    """Per-pipeline fingerprint plus the grouped pattern candidates."""

    by_pipeline: dict[str, tuple[str, str]] = field(default_factory=dict)  # name -> (id, text)
    candidates: list[dict] = field(default_factory=list)
    rank_by_id: dict[str, int] = field(default_factory=dict)


def build_fingerprints(estate: Estate, labels: dict[str, str], warnings: WarningsLog,
                       onprem_pipelines: set[str] | None = None) -> FingerprintResult:
    """Fingerprint every pipeline (Steps 1-6) and group them into pattern candidates (Step 7)."""
    fp = Fingerprinter(labels, warnings)
    res = FingerprintResult()
    for name in sorted(estate.pipelines):
        text = fp.pipeline_text(estate.pipelines[name])
        res.by_pipeline[name] = (fingerprint_id(text), text)
    onprem_pipelines = onprem_pipelines or set()
    groups: dict[str, list[str]] = defaultdict(list)
    texts: dict[str, str] = {}
    for name, (fid, text) in res.by_pipeline.items():
        groups[fid].append(name)
        texts[fid] = text
    total = len(res.by_pipeline) or 1
    ordered = sorted(groups, key=lambda f: (-len(groups[f]), texts[f]))
    cumulative = 0.0
    for rank, fid in enumerate(ordered, start=1):
        names = sorted(groups[fid])
        pct = round(100.0 * len(names) / total, 1)
        cumulative = round(cumulative + pct, 1)
        res.rank_by_id[fid] = rank
        res.candidates.append({
            "rank": rank, "fingerprint_id": fid, "fingerprint_text": texts[fid],
            "pipeline_count": len(names), "percent_of_pipelines": pct,
            "cumulative_percent": min(cumulative, 100.0), "example_pipelines": names[:5],
            "uses_onprem_count": sum(1 for n in names if n in onprem_pipelines),
        })
    return res
