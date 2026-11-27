"""Computes every reported figure once so all reports show identical numbers (Section 7.8)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from . import __version__
from .config_tables import ConfigTable
from .inventory import Inventory
from .models import Estate
from .warnings_log import WarningsLog


def pct(part: int | float, whole: int | float) -> float:
    """Percentage (0-100) as a float; 0 when whole is 0."""
    return 100.0 * part / whole if whole else 0.0


def whole_pct(part: int | float, whole: int | float) -> int:
    """Percentage rounded half up to a whole number."""
    return int(pct(part, whole) + 0.5)


def fmt_int(n: int) -> str:
    """Thousands separators, e.g. 3,870."""
    return f"{n:,}"


def warning_kind(message: str) -> str:
    """Plain-language family of a warning message, used for summaries."""
    m = message.lower()
    rules = [
        ("could not parse", "unparseable files"),
        ("unresolved", "unresolved (expression-based) references"),
        ("dataset", "missing dataset references"),
        ("linked service '", "missing linked service references"),
        ("integration runtime", "missing integration runtimes"),
        ("referenced pipeline", "missing pipeline references"),
        ("data flow", "missing data flow references"),
        ("unknown activity type", "unknown activity types"),
        ("unknown linked service type", "unknown linked service types"),
        ("cycle", "dependency cycles"),
        ("dependency on unknown", "dependencies on unknown activities"),
        ("config table", "config tables that could not be identified"),
        ("sensitive", "sensitive config table columns"),
        ("truncated", "values truncated for Excel"),
    ]
    for key, label in rules:
        if key in m:
            return label
    return "other issues"


REASON_TEXT = {
    "onprem_source": "on-prem sources", "deep_nesting": "deep nesting", "many_activities": "large activity counts",
    "moderate_activities": "moderate activity counts", "has_container": "container activities",
    "calls_children": "child pipeline calls", "external_call": "external calls",
    "error_handling_path": "error-handling paths", "simple": "simple structure",
}


def reason_text(reason: str) -> str:
    """Readable text for a complexity reason code."""
    if reason.startswith("complex_activity:"):
        t = reason.split(":", 1)[1]
        return "data flow activities" if t == "ExecuteDataFlow" else f"{t} activities"
    return REASON_TEXT.get(reason, reason)


@dataclass
class ReportOptions:
    """Report branding and header values from the command line."""

    client_name: str = ""
    project_name: str = "ADF Migration Discovery"
    prepared_by: str = ""
    classification: str = "Confidential"
    logo: str = ""
    accent_color: str = "#1F4E79"


@dataclass
class Metrics:
    """All figures shown in summary.md, the HTML report and the Excel Summary sheet."""

    input_path: str = ""
    scan_timestamp: str = ""
    agent_version: str = __version__
    totals: dict[str, int] = field(default_factory=dict)
    activity_types: list[tuple[str, int]] = field(default_factory=list)
    categories: list[tuple[str, int]] = field(default_factory=list)
    onprem_pipelines: list[str] = field(default_factory=list)
    onprem_pct: int = 0
    onprem_linked_services: list[tuple[str, int]] = field(default_factory=list)
    no_trigger_total: int = 0
    no_trigger_called: int = 0
    possibly_unused: list[str] = field(default_factory=list)
    complexity: dict[str, int] = field(default_factory=dict)
    complexity_pct: dict[str, int] = field(default_factory=dict)
    complexity_reasons: list[tuple[str, int]] = field(default_factory=list)
    high_reasons: list[tuple[str, int]] = field(default_factory=list)
    call_chains: list[tuple[str, list[str]]] = field(default_factory=list)
    distinct_fingerprints: int = 0
    top10: list[dict[str, Any]] = field(default_factory=list)
    top10_coverage: int = 0
    single_pipeline_fingerprints: int = 0
    triggers_by_type: list[tuple[str, int]] = field(default_factory=list)
    triggers_by_state: list[tuple[str, int]] = field(default_factory=list)
    trigger_frequencies: list[tuple[str, int]] = field(default_factory=list)
    stopped_triggers: list[str] = field(default_factory=list)
    event_triggers: list[str] = field(default_factory=list)
    config_total: int = 0
    config_by_role: list[tuple[str, int]] = field(default_factory=list)
    config_by_status: list[tuple[str, int]] = field(default_factory=list)
    config_sensitive_tables: int = 0
    config_dependent_pipelines: int = 0
    metadata_request_generated: bool = False
    pending_databases: list[str] = field(default_factory=list)
    warnings_total: int = 0
    warnings_by_type: list[tuple[str, int]] = field(default_factory=list)
    warnings_by_kind: list[tuple[str, int]] = field(default_factory=list)

    def kpis(self) -> list[tuple[str, int, bool]]:
        """The eight headline KPIs as (label, value, is_percent)."""
        return [
            ("Pipelines", self.totals.get("pipelines", 0), False),
            ("Activities", self.totals.get("activities_total", 0), False),
            ("Linked services", self.totals.get("linked_services", 0), False),
            ("Triggers", self.totals.get("triggers", 0), False),
            ("Distinct patterns", self.distinct_fingerprints, False),
            ("Top 10 pattern coverage (%)", self.top10_coverage, True),
            ("On-prem pipelines", len(self.onprem_pipelines), False),
            ("Possibly unused pipelines", len(self.possibly_unused), False),
        ]

    @staticmethod
    def kpi_text(value: int, is_percent: bool) -> str:
        """Display text for a KPI value."""
        return f"{value}%" if is_percent else fmt_int(value)


def _ordered(counter: Counter) -> list[tuple[str, int]]:
    return sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))


def compute_metrics(estate: Estate, inv: Inventory, config_tables: dict[str, ConfigTable], warnings: WarningsLog,
                    metadata_request_generated: bool, scan_time: datetime | None = None) -> Metrics:
    """Build the shared Metrics object from the inventory, config tables and warnings."""
    m = Metrics(input_path=estate.input_path,
                scan_timestamp=(scan_time or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S UTC"))
    n_pl = len(inv.pipelines)
    m.totals = {
        "pipelines": n_pl, "activities_top_level": sum(r["top_level_activity_count"] for r in inv.pipelines),
        "activities_total": len(inv.activities), "datasets": len(estate.datasets),
        "linked_services": len(estate.linked_services), "integration_runtimes": len(estate.integration_runtimes),
        "triggers": len(estate.triggers), "dataflows": len(estate.dataflows),
    }
    m.activity_types = _ordered(Counter(a["activity_type"] for a in inv.activities))
    m.categories = _ordered(Counter(c["category"] for c in inv.connections))
    m.onprem_pipelines = sorted(r["pipeline_name"] for r in inv.pipelines if r["uses_onprem"])
    m.onprem_pct = whole_pct(len(m.onprem_pipelines), n_pl)
    m.onprem_linked_services = [(c["linked_service_name"], c["pipeline_count"]) for c in inv.connections
                                if c["is_onprem"]]
    no_trig = [r for r in inv.pipelines if not r["has_trigger"]]
    m.no_trigger_total = len(no_trig)
    m.no_trigger_called = sum(1 for r in no_trig if r["called_by_pipelines"])
    m.possibly_unused = sorted(r["pipeline_name"] for r in inv.pipelines if r["possibly_unused"])
    cx = Counter(r["complexity"] for r in inv.pipelines)
    m.complexity = {k: cx.get(k, 0) for k in ("Low", "Medium", "High")}
    m.complexity_pct = {k: whole_pct(v, n_pl) for k, v in m.complexity.items()}
    m.complexity_reasons = _ordered(Counter(x for r in inv.pipelines for x in r["complexity_reasons"]))
    m.high_reasons = _ordered(Counter(x for r in inv.pipelines if r["complexity"] == "High"
                                      for x in r["complexity_reasons"]))
    m.call_chains = [(r["pipeline_name"], r["calls_pipelines"]) for r in inv.pipelines
                     if r["calls_pipelines"] and not r["called_by_pipelines"]]
    m.distinct_fingerprints = len(inv.patterns)
    m.top10 = inv.patterns[:10]
    m.top10_coverage = whole_pct(sum(p["pipeline_count"] for p in m.top10), n_pl)
    m.single_pipeline_fingerprints = sum(1 for p in inv.patterns if p["pipeline_count"] == 1)
    m.triggers_by_type = _ordered(Counter(t["trigger_type"] for t in inv.triggers))
    m.triggers_by_state = _ordered(Counter(t["runtime_state"] or "(not set)" for t in inv.triggers))
    m.trigger_frequencies = _ordered(Counter(
        f"{t['interval'] or 1} {t['frequency']}" for t in inv.triggers if t["frequency"]))
    m.stopped_triggers = sorted(t["trigger_name"] for t in inv.triggers if t["runtime_state"] == "Stopped")
    m.event_triggers = sorted(t["trigger_name"] for t in inv.triggers
                              if t["trigger_type"] in ("BlobEventsTrigger", "CustomEventsTrigger"))
    m.config_total = len(config_tables)
    m.config_by_role = _ordered(Counter(r for t in config_tables.values() for r in t.roles))
    m.config_by_status = _ordered(Counter(t.ddl_status for t in config_tables.values()))
    m.config_sensitive_tables = sum(1 for t in config_tables.values() if t.sensitive_columns)
    m.config_dependent_pipelines = len({p for t in config_tables.values() for p in t.pipelines})
    m.metadata_request_generated = metadata_request_generated
    m.pending_databases = sorted({f"{t.server} / {t.database}" for t in config_tables.values()
                                  if t.ddl_status == "PENDING_METADATA"})
    items = warnings.items
    m.warnings_total = len(items)
    m.warnings_by_type = _ordered(Counter(w.object_type for w in items))
    m.warnings_by_kind = _ordered(Counter(warning_kind(w.message) for w in items))
    return m
