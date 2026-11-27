"""Writes the CSV inventory files and summary.md."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable

from .findings import key_findings
from .inventory import UNSORTED_LIST_COLUMNS
from .metrics import Metrics, fmt_int, reason_text

ENCODING = "utf-8-sig"


def cell(value: Any, column: str = "") -> str:
    """CSV text for a typed value: lists ;-joined (sorted unless order matters), booleans true/false."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, set)):
        items = [cell(v) for v in value]
        if column not in UNSORTED_LIST_COLUMNS or isinstance(value, set):
            items = sorted(items, key=str.lower)
        return ";".join(items)
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def write_csv(path: Path, columns: list[str], rows: Iterable[dict[str, Any]]) -> int:
    """Write rows with a fixed column order; returns the number of data rows."""
    n = 0
    with open(path, "w", encoding=ENCODING, newline="") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for r in rows:
            w.writerow([cell(r.get(c), c) for c in columns])
            n += 1
    return n


def _table(headers: list[str], rows: Iterable[Iterable[Any]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("|", "\\|") for x in r) + " |")
    return out


def write_summary_md(path: Path, m: Metrics) -> None:
    """Human-readable Markdown summary built only from the shared metrics."""
    t = m.totals
    L: list[str] = ["# ADF Discovery Summary", ""]
    L += ["## 1. Scan details", "", f"- Input path: `{m.input_path}`", f"- Scan timestamp: {m.scan_timestamp}",
          f"- Agent version: {m.agent_version}", ""]
    L += ["## 2. Totals", ""]
    L += _table(["Object", "Count"], [
        ("Pipelines", fmt_int(t["pipelines"])), ("Activities (top-level)", fmt_int(t["activities_top_level"])),
        ("Activities (total, including nested)", fmt_int(t["activities_total"])),
        ("Datasets", fmt_int(t["datasets"])), ("Linked services", fmt_int(t["linked_services"])),
        ("Integration runtimes", fmt_int(t["integration_runtimes"])), ("Triggers", fmt_int(t["triggers"])),
        ("Data flows", fmt_int(t["dataflows"]))])
    L += ["", "### Key indicators", ""]
    L += _table(["KPI", "Value"], [(k, Metrics.kpi_text(v, p)) for k, v, p in m.kpis()])
    L += ["", "### Key findings", ""]
    L += [f"{i}. {f}" for i, f in enumerate(key_findings(m), start=1)]
    L += ["", "## 3. Activity types", ""]
    L += _table(["Activity type", "Count"], [(a, fmt_int(c)) for a, c in m.activity_types]) or ["None."]
    L += ["", "## 4. Connection categories", ""]
    L += _table(["Category", "Linked services"], [(a, fmt_int(c)) for a, c in m.categories])
    L += ["", "## 5. On-prem usage", "",
          f"{fmt_int(len(m.onprem_pipelines))} pipelines ({m.onprem_pct}%) use on-prem sources.", ""]
    L += [f"- {p}" for p in m.onprem_pipelines]
    L += ["", "## 6. Pipelines without triggers", "",
          f"- Pipelines without a trigger: {fmt_int(m.no_trigger_total)}",
          f"- Of these, called by another pipeline: {fmt_int(m.no_trigger_called)}",
          f"- Neither triggered nor called (possibly unused): {fmt_int(len(m.possibly_unused))}", ""]
    L += ["## Complexity distribution", ""]
    L += _table(["Complexity", "Pipelines", "% of pipelines"],
                [(k, fmt_int(m.complexity[k]), f"{m.complexity_pct[k]}%") for k in ("Low", "Medium", "High")])
    L += ["", "## 7. Pipeline call chains", ""]
    if m.call_chains:
        for parent, children in m.call_chains:
            L.append(f"- {parent}")
            L += [f"  - {c}" for c in children]
    else:
        L.append("No top-level pipelines call child pipelines.")
    L += ["", "## 8. Fingerprint overview", "", f"- Distinct fingerprints: {fmt_int(m.distinct_fingerprints)}",
          f"- Top 10 pattern coverage: {m.top10_coverage}% of pipelines",
          f"- Fingerprints used by only one pipeline: {fmt_int(m.single_pipeline_fingerprints)}", ""]
    L += _table(["Rank", "Fingerprint", "Pipelines"],
                [(p["rank"], f"`{p['fingerprint_text']}`", fmt_int(p["pipeline_count"])) for p in m.top10])
    L += ["", "## 9. Config tables", "", f"- Config tables found: {fmt_int(m.config_total)}",
          f"- Tables with sensitive columns: {fmt_int(m.config_sensitive_tables)}",
          f"- Pipelines that depend on a config table: {fmt_int(m.config_dependent_pipelines)}",
          f"- Metadata request generated: {'yes' if m.metadata_request_generated else 'no'}", ""]
    if m.config_by_role:
        L += _table(["Role", "Tables"], [(r, fmt_int(c)) for r, c in m.config_by_role]) + [""]
    if m.config_by_status:
        L += _table(["DDL status", "Tables"], [(r, fmt_int(c)) for r, c in m.config_by_status]) + [""]
    L += ["## 10. Warnings", "", f"Total warnings: {fmt_int(m.warnings_total)}. See `warnings.csv` for details.", ""]
    if m.high_reasons:
        L += ["## Appendix: most common High complexity reasons", ""]
        L += _table(["Reason", "Pipelines"], [(f"{r} ({reason_text(r)})", fmt_int(c)) for r, c in m.high_reasons])
        L.append("")
    path.write_text("\n".join(L), encoding=ENCODING)
