"""Computes every report figure once (Section 7.8); all writers use the same Metrics object.

Purpose
    summary.md, the HTML report and the Excel report must never show numbers that differ
    from each other or from the CSV files. To guarantee this, every figure is computed
    here, once, from the same rows that are written to CSV.

How it fits in
    __main__.run_scan() calls compute_metrics() after all rows (including warnings) are
    final, then passes the Metrics object to findings.py, report.py, report_html.py and
    report_excel.py.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# Trigger types counted as "event-based" in the reports.
EVENT_TRIGGER_TYPES = {"BlobEventsTrigger", "CustomEventsTrigger"}


def pct(part: int, whole: int) -> float:
    """Percentage rounded to one decimal place; 0.0 when whole is 0."""
    return round(100.0 * part / whole, 1) if whole else 0.0


@dataclass
class Metrics:
    """All shared report metrics.

    Count lists are (name, count) tuples sorted by count descending, then name, so every
    report shows them in the same order.

    Key attributes:
        scan: Input path, scan timestamp and agent version.
        totals: Object counts for the "Totals" / "What was scanned" tables.
        kpis: The eight headline KPIs, as (label, value). Shown identically in every report.
        complexity: (rating, count, percent) for Low, Medium and High, in that order.
        top10 / top10_coverage: The ten most common patterns and the share of pipelines they cover.
        pattern_rank / fingerprint_of: Pipeline name -> pattern rank / fingerprint ID.
    """

    scan: dict[str, str] = field(default_factory=dict)
    totals: list[tuple[str, int]] = field(default_factory=list)
    kpis: list[tuple[str, Any]] = field(default_factory=list)
    activity_type_counts: list[tuple[str, int]] = field(default_factory=list)
    category_counts: list[tuple[str, int]] = field(default_factory=list)
    pipeline_count: int = 0
    activity_count: int = 0
    onprem_pipelines: list[str] = field(default_factory=list)
    onprem_pct: float = 0.0
    onprem_linked_services: list[tuple[str, int]] = field(default_factory=list)
    no_trigger_total: int = 0
    no_trigger_called: int = 0
    possibly_unused: list[str] = field(default_factory=list)
    complexity: list[tuple[str, int, float]] = field(default_factory=list)
    complexity_reasons: list[tuple[str, int]] = field(default_factory=list)
    high_reasons: list[tuple[str, int]] = field(default_factory=list)
    distinct_fingerprints: int = 0
    top10: list[dict[str, Any]] = field(default_factory=list)
    top10_coverage: float = 0.0
    single_pipeline_fingerprints: int = 0
    pattern_rank: dict[str, int] = field(default_factory=dict)
    fingerprint_of: dict[str, str] = field(default_factory=dict)
    triggers_by_type: list[tuple[str, int]] = field(default_factory=list)
    triggers_by_state: list[tuple[str, int]] = field(default_factory=list)
    trigger_frequencies: list[tuple[str, int]] = field(default_factory=list)
    stopped_triggers: list[str] = field(default_factory=list)
    event_triggers: list[str] = field(default_factory=list)
    call_chains: list[tuple[str, list[str]]] = field(default_factory=list)
    config_total: int = 0
    config_by_role: list[tuple[str, int]] = field(default_factory=list)
    config_by_status: list[tuple[str, int]] = field(default_factory=list)
    config_sensitive_tables: int = 0
    config_dependent_pipelines: int = 0
    metadata_request_generated: bool = False
    pending_databases: list[str] = field(default_factory=list)
    warnings_total: int = 0
    warnings_by_type: list[tuple[str, int]] = field(default_factory=list)


def _sorted_counts(c: Counter) -> list[tuple[str, int]]:
    """Counter items sorted by count descending, then name (a stable, repeatable order)."""
    return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))


def compute_metrics(data: dict[str, list[dict[str, Any]]], repo_counts: dict[str, int], scan: dict[str, str],
                    request_generated: bool) -> Metrics:
    """Compute all metrics from the output rows (the same rows written to CSV).

    Args:
        data: All output rows keyed by "pipelines", "activities", "connections", "triggers",
            "patterns", "fingerprints", "config_tables" and "warnings".
        repo_counts: Counts not visible in the rows: "datasets", "integration_runtimes", "dataflows".
        scan: Scan details (input_path, timestamp, version).
        request_generated: Whether source_metadata_request/ was written.

    Returns:
        A fully populated Metrics object.
    """
    m = Metrics(scan=scan)
    pls, acts, conns, trigs = data["pipelines"], data["activities"], data["connections"], data["triggers"]
    pats, cfg, warns = data["patterns"], data["config_tables"], data["warnings"]

    # Totals and estate composition.
    m.pipeline_count, m.activity_count = len(pls), len(acts)
    top_level = sum(p["top_level_activity_count"] for p in pls)
    m.totals = [("Pipelines", len(pls)), ("Activities (top-level)", top_level), ("Activities (total)", len(acts)),
                ("Datasets", repo_counts["datasets"]), ("Linked services", len(conns)),
                ("Integration runtimes", repo_counts["integration_runtimes"]), ("Triggers", len(trigs)),
                ("Data flows", repo_counts["dataflows"])]
    m.activity_type_counts = _sorted_counts(Counter(a["activity_type"] for a in acts))
    m.category_counts = _sorted_counts(Counter(c["category"] for c in conns))

    # On-prem usage and pipelines without triggers.
    m.onprem_pipelines = sorted(p["pipeline_name"] for p in pls if p["uses_onprem"])
    m.onprem_pct = pct(len(m.onprem_pipelines), len(pls))
    m.onprem_linked_services = [(c["linked_service_name"], c["pipeline_count"]) for c in conns if c["is_onprem"]]
    no_trig = [p for p in pls if not p["has_trigger"]]
    m.no_trigger_total = len(no_trig)
    m.no_trigger_called = sum(1 for p in no_trig if p["called_by_pipelines"])
    m.possibly_unused = sorted(p["pipeline_name"] for p in pls if p["possibly_unused"])

    # Complexity distribution and reasons (High reasons feed key finding 5).
    cx = Counter(p["complexity"] for p in pls)
    m.complexity = [(k, cx.get(k, 0), pct(cx.get(k, 0), len(pls))) for k in ("Low", "Medium", "High")]
    m.complexity_reasons = _sorted_counts(Counter(r for p in pls for r in p["complexity_reasons"]))
    m.high_reasons = _sorted_counts(Counter(r for p in pls if p["complexity"] == "High"
                                            for r in p["complexity_reasons"]))

    # Patterns. Top 10 coverage is the cumulative percentage at the last of the top 10, so
    # it matches the cumulative_percent column in pattern_candidates.csv exactly.
    m.distinct_fingerprints = len(pats)
    m.top10 = pats[:10]
    m.top10_coverage = m.top10[-1]["cumulative_percent"] if m.top10 else 0.0
    m.single_pipeline_fingerprints = sum(1 for p in pats if p["pipeline_count"] == 1)
    rank = {p["fingerprint_id"]: p["rank"] for p in pats}
    m.fingerprint_of = {f["pipeline_name"]: f["fingerprint_id"] for f in data["fingerprints"]}
    m.pattern_rank = {n: rank[f] for n, f in m.fingerprint_of.items()}

    # Triggers and call chains (top-level parents only, i.e. callers nobody else calls).
    m.triggers_by_type = _sorted_counts(Counter(t["trigger_type"] for t in trigs))
    m.triggers_by_state = _sorted_counts(Counter(t["runtime_state"] or "(not set)" for t in trigs))
    m.trigger_frequencies = _sorted_counts(Counter(t["frequency"] for t in trigs if t["frequency"]))
    m.stopped_triggers = sorted(t["trigger_name"] for t in trigs if t["runtime_state"] == "Stopped")
    m.event_triggers = sorted(t["trigger_name"] for t in trigs if t["trigger_type"] in EVENT_TRIGGER_TYPES)
    m.call_chains = [(p["pipeline_name"], p["calls_pipelines"]) for p in pls
                     if p["calls_pipelines"] and not p["called_by_pipelines"]]

    # Config tables. A table can have several roles, so role counts may add up to more than the total.
    m.config_total = len(cfg)
    m.config_by_role = _sorted_counts(Counter(r for c in cfg for r in c["roles"]))
    m.config_by_status = _sorted_counts(Counter(c["ddl_status"] for c in cfg))
    m.config_sensitive_tables = sum(1 for c in cfg if c["sensitive_columns"])
    m.config_dependent_pipelines = len({p for c in cfg for p in c["pipelines"]})
    m.metadata_request_generated = request_generated
    m.pending_databases = sorted({f"{c['server']} / {c['database']}" for c in cfg
                                  if c["ddl_status"] == "PENDING_METADATA"})

    # Warnings and the headline KPIs.
    m.warnings_total = len(warns)
    m.warnings_by_type = _sorted_counts(Counter(w["object_type"] for w in warns))
    m.kpis = [("Pipelines", len(pls)), ("Activities", len(acts)), ("Linked services", len(conns)),
              ("Triggers", len(trigs)), ("Distinct patterns", len(pats)),
              ("Top 10 pattern coverage (%)", m.top10_coverage), ("On-prem pipelines", len(m.onprem_pipelines)),
              ("Possibly unused pipelines", len(m.possibly_unused))]
    return m


def fmt_num(value: Any) -> str:
    """Format a KPI value for text reports: thousands separators; one decimal for floats.

    summary.md and the HTML report both use this function, so their KPI values are identical.
    """
    if isinstance(value, float):
        return f"{value:,.1f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)
