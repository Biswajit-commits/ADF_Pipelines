"""Writes the CSV inventory files and summary.md.

Purpose
    Turns the in-memory rows into the files other tools depend on, and writes the
    human-readable Markdown summary.

Main responsibilities
    - CSV_FILES: which data key is written to which CSV file, with which columns.
    - cell_text(): the single formatting rule for text output (lists, booleans, None).
    - write_all_csv() / write_csv(): UTF-8-with-BOM CSV files that open cleanly in Excel.
    - write_summary_md(): summary.md, built only from the shared Metrics object.
    - COLUMN_DOCS and ReportOptions: shared with the HTML and Excel writers.

How it fits in
    Called by __main__.run_scan() after metrics are computed. CSV files are always written,
    whatever --formats says, because downstream tools need them.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from . import models as M
from .findings import key_findings
from .metrics import Metrics, fmt_num

# (data key in run_scan()'s data dict, output file name, column order from models.py)
CSV_FILES: list[tuple[str, str, list[str]]] = [
    ("pipelines", "pipeline_inventory.csv", M.PIPELINE_COLUMNS),
    ("activities", "activity_inventory.csv", M.ACTIVITY_COLUMNS),
    ("connections", "connection_inventory.csv", M.CONNECTION_COLUMNS),
    ("triggers", "trigger_inventory.csv", M.TRIGGER_COLUMNS),
    ("warnings", "warnings.csv", M.WARNING_COLUMNS),
    ("fingerprints", "pipeline_fingerprints.csv", M.FINGERPRINT_COLUMNS),
    ("patterns", "pattern_candidates.csv", M.PATTERN_COLUMNS),
    ("config_tables", "config_tables.csv", M.CONFIG_TABLE_COLUMNS),
    ("config_columns", "config_table_columns.csv", M.CONFIG_COLUMN_COLUMNS),
]

# Column definitions used by the Excel Read Me sheet and the HTML appendix.
COLUMN_DOCS: dict[str, str] = {
    "pipeline_name": "Pipeline name", "folder": "ADF folder path",
    "total_activity_count": "All activities including nested ones",
    "top_level_activity_count": "Activities directly in the pipeline",
    "max_nesting_depth": "0 if no containers; 1 if containers have no nested containers; and so on",
    "activity_types": "Distinct activity types used (including nested)", "parameter_count": "Number of parameters",
    "parameter_names": "Parameter names", "variable_count": "Number of variables",
    "calls_pipelines": "Child pipelines called via ExecutePipeline", "called_by_pipelines": "Pipelines that call it",
    "triggers": "Triggers that start it", "has_trigger": "True if at least one trigger starts it",
    "uses_onprem": "True if any activity resolves to an on-prem linked service",
    "uses_dataflow": "True if it contains ExecuteDataFlow", "linked_services_used": "Distinct linked services used",
    "possibly_unused": "True if not triggered and not called by another pipeline",
    "complexity": "Low, Medium or High", "complexity_reasons": "Rules that set the rating",
    "activity_name": "Activity name", "activity_type": "ADF activity type", "short_label": "Short label",
    "parent_activity": "Container activity, empty for top-level", "branch": "loop, ifTrue, ifFalse, case:<value>, default",
    "nesting_depth": "0 for top-level, 1 inside one container, etc.",
    "level": "Dependency level within its own activity list", "depends_on": "ActivityName:Conditions entries",
    "dependency_prefix": "(onFail), (onDone), (onSkip) prefix", "source_datasets": "Source dataset(s)",
    "sink_datasets": "Copy output dataset(s)", "linked_services": "Linked services resolved",
    "source_category": "Connection category of the source", "sink_category": "Connection category of the Copy sink",
    "child_pipeline": "ExecutePipeline target", "wait_on_completion": "ExecutePipeline waitOnCompletion",
    "dataflow_name": "ExecuteDataFlow data flow", "is_sequential": "ForEach isSequential",
    "batch_count": "ForEach batchCount", "timeout": "policy.timeout", "retry": "policy.retry",
    "state": "Active or Inactive", "on_inactive_mark_as": "Outcome reported for inactive activities",
    "linked_service_name": "Linked service name", "linked_service_type": "ADF linked service type",
    "category": "Connection category (with -onprem suffix)", "integration_runtime": "Integration runtime name",
    "integration_runtime_type": "SelfHosted, Managed or Unknown", "is_onprem": "True if the IR is SelfHosted",
    "is_parameterized": "True if it has parameters", "uses_key_vault": "True if secrets come from Azure Key Vault",
    "dataset_count": "Datasets using it", "pipeline_count": "Number of pipelines", "pipelines": "Pipeline names",
    "trigger_name": "Trigger name", "trigger_type": "ADF trigger type", "runtime_state": "Started, Stopped or empty",
    "frequency": "Schedule frequency", "interval": "Interval", "start_time": "Start time",
    "time_zone": "Time zone", "schedule_details": "Compact JSON of recurrence.schedule",
    "event_details": "Event trigger filters", "object_type": "Object type", "object_name": "Name or file path",
    "message": "Description of the issue", "fingerprint_id": "10-character pattern ID",
    "fingerprint_text": "Structural pattern text", "activity_count": "Total activities including nested",
    "rank": "Rank by pipeline count", "percent_of_pipelines": "Share of pipelines",
    "cumulative_percent": "Running total of percent_of_pipelines", "example_pipelines": "Up to 5 pipelines",
    "uses_onprem_count": "Pipelines using on-prem sources", "pattern_rank": "Rank of the pipeline's pattern",
    "config_table_id": "linked_service|schema|table (lower case)", "linked_service": "Linked service name",
    "server": "Server name or UNRESOLVED", "database": "Database name or UNRESOLVED", "schema": "Schema",
    "table": "Table", "source_procedure": "Procedure for procedure-based lookups",
    "access_methods": "query, stored_procedure, table or expression", "roles": "loop_driver, single_value or other",
    "lookup_activities": "PipelineName.ActivityName entries", "sample_query": "First query (max 1,000 chars)",
    "column_count": "Columns from metadata", "row_count": "Rows from metadata",
    "primary_key": "Primary key columns in order", "sensitive_columns": "Column names flagged as sensitive",
    "ddl_status": "Metadata / DDL status", "source_ddl_file": "Reconstructed source DDL file",
    "data_file": "Returned data file name", "column_name": "Column name", "ordinal_position": "Position",
    "data_type": "Source data type", "max_length": "Character length, MAX or empty",
    "numeric_precision": "Precision", "numeric_scale": "Scale", "datetime_precision": "Datetime precision",
    "is_nullable": "Nullable", "default_value": "Source default expression", "is_identity": "Identity column",
    "identity_seed": "Identity seed", "identity_increment": "Identity increment",
    "is_primary_key": "Part of the primary key", "primary_key_ordinal": "Position in the primary key",
    "is_sensitive": "Name suggests a secret",
}


def cell_text(value: Any, column: str, sep: str = ";") -> str:
    """Format one value for text output: lists joined, booleans true/false, None empty.

    Args:
        value: A row value (str, int, float, bool, list, set or None).
        column: Column name; decides whether list items are sorted (see models.ORDERED_LIST_COLUMNS).
        sep: List separator: ";" for CSV (the contract), "; " for the readable reports.

    Returns:
        The text to write into the cell.
    """
    # bool must be checked before other types: in Python, True is also an int.
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, set)):
        items = [str(v) for v in value]
        if column not in M.ORDERED_LIST_COLUMNS:
            items = sorted(items)
        return sep.join(items)
    return str(value)


def write_csv(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    """Write rows to a UTF-8-with-BOM CSV with a fixed column order.

    The BOM (utf-8-sig) makes Excel detect UTF-8 correctly. A file with no rows still gets
    its header, so consumers can always rely on the columns being present.

    Side effects:
        Creates or overwrites ``path``.
    """
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for r in rows:
            w.writerow([cell_text(r.get(c), c) for c in columns])


def write_all_csv(out_dir: Path, data: dict[str, list[dict[str, Any]]]) -> None:
    """Write every CSV output file listed in CSV_FILES into out_dir."""
    for key, name, cols in CSV_FILES:
        write_csv(out_dir / name, cols, data[key])


def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    """Markdown table lines (header, separator and one line per row)."""
    def esc(v: Any) -> str:
        """Escape "|" so values cannot break the table layout."""
        return str(v).replace("|", "\\|")
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(esc(v) for v in r) + " |" for r in rows]
    return lines


def write_summary_md(path: Path, m: Metrics) -> None:
    """Write summary.md from the shared metrics.

    Section numbering follows spec Section 7.5. The "Key metrics" table holds the same
    eight KPIs as the HTML and Excel reports, and the tests compare them across all three.
    The spec places the "Complexity distribution" section right after section 6.

    Side effects:
        Creates or overwrites ``path``.
    """
    L: list[str] = ["# ADF Discovery Summary", "", "## 1. Scan details", "",
                    f"- Input path: {m.scan['input_path']}", f"- Scan timestamp: {m.scan['timestamp']}",
                    f"- Agent version: {m.scan['version']}", "", "## 2. Totals", ""]
    L += _table(["Object", "Count"], [[k, fmt_num(v)] for k, v in m.totals])
    L += ["", "### Key metrics", ""]
    L += _table(["KPI", "Value"], [[k, fmt_num(v)] for k, v in m.kpis])
    L += ["", "### Key findings", ""] + [f"{i}. {f}" for i, f in enumerate(key_findings(m), 1)]
    L += ["", "## 3. Activity types", ""]
    L += _table(["Activity type", "Count"], [[k, fmt_num(v)] for k, v in m.activity_type_counts])
    L += ["", "## 4. Connection categories", ""]
    L += _table(["Category", "Linked services"], [[k, fmt_num(v)] for k, v in m.category_counts])
    L += ["", "## 5. On-prem usage", "",
          f"{len(m.onprem_pipelines):,} pipelines ({m.onprem_pct:.1f}%) use on-prem sources.", ""]
    L += [f"- {p}" for p in m.onprem_pipelines]
    L += ["", "## 6. Pipelines without triggers", "",
          f"- Without a trigger: {m.no_trigger_total:,}",
          f"- Called by another pipeline: {m.no_trigger_called:,}",
          f"- Neither triggered nor called (possibly unused): {len(m.possibly_unused):,}", ""]
    L += [f"  - {p}" for p in m.possibly_unused]
    L += ["", "## Complexity distribution", ""]
    L += _table(["Complexity", "Pipelines", "Percent"], [[k, fmt_num(n), f"{p:.1f}%"] for k, n, p in m.complexity])
    L += ["", "## 7. Pipeline call chains", ""]
    L += [f"- {parent} -> {', '.join(kids)}" for parent, kids in m.call_chains] or ["No call chains found."]
    L += ["", "## 8. Fingerprint overview", "", f"- Distinct fingerprints: {m.distinct_fingerprints:,}",
          f"- Top 10 coverage: {m.top10_coverage:.1f}% of pipelines",
          f"- Fingerprints shared by only one pipeline: {m.single_pipeline_fingerprints:,}", ""]
    L += _table(["Rank", "Fingerprint", "Pipelines"],
                [[p["rank"], f"`{p['fingerprint_text']}`", p["pipeline_count"]] for p in m.top10])
    L += ["", "## 9. Config tables", "", f"- Config tables found: {m.config_total:,}",
          f"- Pipelines depending on a config table: {m.config_dependent_pipelines:,}",
          f"- Tables with sensitive columns: {m.config_sensitive_tables:,}",
          f"- Metadata request generated: {'yes' if m.metadata_request_generated else 'no'}", ""]
    L += _table(["Role", "Tables"], [[k, v] for k, v in m.config_by_role]) + [""]
    L += _table(["ddl_status", "Tables"], [[k, v] for k, v in m.config_by_status])
    L += ["", "## 10. Warnings", "", f"Total warnings: {m.warnings_total:,}. See `warnings.csv` for details.", ""]
    path.write_text("\n".join(L), encoding="utf-8-sig")


class ReportOptions:
    """Branding and presentation options for the client reports.

    Holds the values of --client-name, --project-name, --prepared-by, --classification,
    --logo and --accent-color. Used by report_html.py and report_excel.py only; the CSV
    files never contain branding.
    """

    def __init__(self, client_name: str = "", project_name: str = "ADF Migration Discovery", prepared_by: str = "",
                 classification: str = "Confidential", logo: str | None = None,
                 accent_color: str = "#1F4E79") -> None:
        """Store report options.

        Args:
            client_name: Shown in the report headers; may be empty.
            project_name: Engagement name; also the Excel "subject" property.
            prepared_by: Author or team; also the Excel "creator" property.
            classification: Confidentiality label shown in the header and footer.
            logo: Optional PNG or SVG path, embedded in the HTML report.
            accent_color: Hex colour such as "#1F4E79" used for headers and charts.
        """
        self.client_name = client_name
        self.project_name = project_name
        self.prepared_by = prepared_by
        self.classification = classification
        self.logo = logo
        self.accent_color = accent_color
