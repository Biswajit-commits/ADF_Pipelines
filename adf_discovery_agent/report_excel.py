"""Formatted Excel client report (Section 7.10), generated with openpyxl."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config_tables import CONFIG_COLUMN_COLUMNS, CONFIG_TABLE_COLUMNS
from .findings import key_findings
from .inventory import (ACTIVITY_COLUMNS, CONNECTION_COLUMNS, FINGERPRINT_COLUMNS, PATTERN_COLUMNS,
                        PIPELINE_COLUMNS, TRIGGER_COLUMNS, Inventory)
from .metrics import Metrics, ReportOptions
from .report_html import CATEGORY_DEFINITIONS, COMPLEXITY_RULES
from .warnings_log import WARNING_COLUMNS, WarningsLog

MAX_CELL = 32000
PERCENT_COLUMNS = {"percent_of_pipelines", "cumulative_percent"}
FILL_ONPREM = PatternFill("solid", fgColor="FCE4D6")
FILL_UNUSED = PatternFill("solid", fgColor="E7E6E6")
FILL_SENSITIVE = PatternFill("solid", fgColor="FFC7CE")
FILL_COMPLEXITY = {"Low": PatternFill("solid", fgColor="C6EFCE"), "Medium": PatternFill("solid", fgColor="FFEB9C"),
                   "High": PatternFill("solid", fgColor="FFC7CE")}

SHEET_PURPOSE = [
    ("Summary", "Report header, headline KPIs, key findings and summary charts."),
    ("Pattern Candidates", "Groups of pipelines that share the same structural fingerprint (pattern_candidates.csv)."),
    ("Pipelines", "One row per pipeline (pipeline_inventory.csv) plus fingerprint_id and pattern_rank."),
    ("Activities", "One row per activity, including nested activities (activity_inventory.csv)."),
    ("Connections", "One row per linked service (connection_inventory.csv)."),
    ("Triggers", "One row per trigger (trigger_inventory.csv)."),
    ("Fingerprints", "Structural fingerprint of every pipeline (pipeline_fingerprints.csv)."),
    ("Config Tables", "Control tables read by Lookup activities (config_tables.csv)."),
    ("Config Table Columns", "Columns of config tables with loaded metadata (config_table_columns.csv); "
                             "sensitive columns highlighted."),
    ("Warnings", "Issues found during the scan (warnings.csv)."),
    ("Read Me", "This sheet: sheet purposes, column definitions, rules and categories."),
]

COLUMN_DOCS: dict[str, str] = {
    "pipeline_name": "Pipeline name", "folder": "ADF folder path",
    "total_activity_count": "All activities including nested ones",
    "top_level_activity_count": "Activities directly in the pipeline's activity list",
    "max_nesting_depth": "0 with no containers; 1 if containers hold no containers; and so on",
    "activity_types": "Distinct activity types used, including nested", "parameter_count": "Number of parameters",
    "parameter_names": "Parameter names", "variable_count": "Number of variables",
    "calls_pipelines": "Child pipelines called via ExecutePipeline", "called_by_pipelines": "Pipelines calling this one",
    "triggers": "Triggers that start this pipeline", "has_trigger": "At least one trigger starts it",
    "uses_onprem": "Any activity resolves to an on-prem linked service",
    "uses_dataflow": "Contains an ExecuteDataFlow activity",
    "linked_services_used": "Distinct linked services used (via datasets or directly)",
    "possibly_unused": "No trigger and not called by any other pipeline", "complexity": "Low, Medium or High",
    "complexity_reasons": "Rules that set the rating", "fingerprint_id": "10-character structural fingerprint ID",
    "pattern_rank": "Rank of the pipeline's fingerprint in Pattern Candidates",
    "activity_name": "Activity name", "activity_type": "ADF activity type",
    "short_label": "Short label used in fingerprints (without nested content)",
    "parent_activity": "Container activity, empty for top-level", "branch": "loop, ifTrue, ifFalse, case:<value>, default",
    "nesting_depth": "0 for top-level, 1 inside one container, etc.",
    "level": "Dependency level within its own activity list", "depends_on": "Upstream activities with conditions",
    "dependency_prefix": "Prefix for non-Succeeded dependencies, e.g. (onFail)",
    "source_datasets": "Copy inputs or the dataset read", "sink_datasets": "Copy outputs",
    "linked_services": "Linked services resolved for the activity", "source_category": "Category of the source",
    "sink_category": "Category of the sink", "child_pipeline": "Pipeline called by ExecutePipeline",
    "wait_on_completion": "ExecutePipeline waits for the child", "dataflow_name": "Data flow run by ExecuteDataFlow",
    "is_sequential": "ForEach runs sequentially", "batch_count": "ForEach batch count",
    "timeout": "Activity policy timeout", "retry": "Activity policy retry count",
    "linked_service_name": "Linked service name", "linked_service_type": "ADF linked service type",
    "category": "Connection category (with -onprem suffix when applicable)",
    "integration_runtime": "Integration runtime name", "integration_runtime_type": "SelfHosted, Managed or Unknown",
    "is_onprem": "Runs on a SelfHosted integration runtime", "is_parameterized": "Linked service has parameters",
    "uses_key_vault": "A secret comes from Azure Key Vault", "dataset_count": "Datasets using it",
    "pipeline_count": "Number of pipelines", "pipelines": "Pipeline names", "trigger_name": "Trigger name",
    "trigger_type": "ADF trigger type", "runtime_state": "Started, Stopped or empty",
    "frequency": "Schedule frequency", "interval": "Schedule interval", "start_time": "Start time",
    "time_zone": "Time zone", "schedule_details": "Compact JSON of recurrence.schedule",
    "event_details": "Event trigger filter details", "fingerprint_text": "Structural fingerprint text",
    "activity_count": "Total activities including nested", "rank": "Rank by pipeline count",
    "percent_of_pipelines": "Share of all pipelines", "cumulative_percent": "Running total of the share",
    "example_pipelines": "Up to five example pipelines", "uses_onprem_count": "Pipelines in the group using on-prem",
    "config_table_id": "linked_service|schema|table (lower case)", "linked_service": "Linked service name",
    "server": "Source server name, or UNRESOLVED", "database": "Source database name, or UNRESOLVED",
    "schema": "Schema name", "table": "Table name", "source_procedure": "Procedure for procedure-based lookups",
    "access_methods": "query, stored_procedure, table or expression", "roles": "loop_driver, single_value or other",
    "lookup_activities": "PipelineName.ActivityName entries", "sample_query": "First query found (max 1,000 chars)",
    "column_count": "Columns, from metadata", "row_count": "Rows, from metadata",
    "primary_key": "Primary key columns in order", "sensitive_columns": "Column names that look like secrets",
    "ddl_status": "Metadata / DDL status", "source_ddl_file": "Reconstructed source DDL file",
    "data_file": "Data export file name, if provided", "column_name": "Column name",
    "ordinal_position": "Column position", "data_type": "Source data type", "max_length": "Character length or MAX",
    "numeric_precision": "Numeric precision", "numeric_scale": "Numeric scale",
    "datetime_precision": "Datetime precision", "is_nullable": "Column allows NULL",
    "default_value": "Source default expression", "is_identity": "Identity column", "identity_seed": "Identity seed",
    "identity_increment": "Identity increment", "is_primary_key": "Part of the primary key",
    "primary_key_ordinal": "Position in the primary key", "is_sensitive": "Name suggests a secret",
    "object_type": "Type of object the warning relates to", "object_name": "Object name or file path",
    "message": "Description of the issue",
}


def _value(v: Any, column: str) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (list, tuple, set)):
        items = [str(x) for x in v]
        return "; ".join(items if isinstance(v, (list, tuple)) else sorted(items))
    if column in PERCENT_COLUMNS and isinstance(v, (int, float)):
        return v / 100.0
    return v


def prepare_sheets(inv: Inventory, config_rows: list[dict[str, Any]], column_rows: list[dict[str, Any]],
                   warnings: WarningsLog) -> dict[str, tuple[list[str], list[list[Any]]]]:
    """Convert inventory rows to cell values; values over the Excel limit are truncated with a warning."""
    rank = {p["fingerprint_id"]: p["rank"] for p in inv.patterns}
    fp = {f["pipeline_name"]: f["fingerprint_id"] for f in inv.fingerprints}
    pipelines = [{**p, "fingerprint_id": fp.get(p["pipeline_name"], ""),
                  "pattern_rank": rank.get(fp.get(p["pipeline_name"], ""))} for p in inv.pipelines]
    spec = [
        ("Pattern Candidates", PATTERN_COLUMNS, inv.patterns),
        ("Pipelines", PIPELINE_COLUMNS + ["fingerprint_id", "pattern_rank"], pipelines),
        ("Activities", ACTIVITY_COLUMNS, inv.activities),
        ("Connections", CONNECTION_COLUMNS, inv.connections),
        ("Triggers", TRIGGER_COLUMNS, inv.triggers),
        ("Fingerprints", FINGERPRINT_COLUMNS, inv.fingerprints),
        ("Config Tables", CONFIG_TABLE_COLUMNS, config_rows),
        ("Config Table Columns", CONFIG_COLUMN_COLUMNS, column_rows),
    ]
    out: dict[str, tuple[list[str], list[list[Any]]]] = {}
    for sheet, cols, rows in spec:
        data = []
        for r in rows:
            line = []
            for c in cols:
                v = _value(r.get(c), c)
                if isinstance(v, str) and len(v) > MAX_CELL:
                    v = v[:MAX_CELL] + "...[truncated]"
                    warnings.add("file", f"{sheet}.{c}", "Value truncated to the Excel cell limit (32,000 characters)",
                                 r.get("pipeline_name", ""))
                line.append(v)
            data.append(line)
        out[sheet] = (cols, data)
    return out


def _style_header(ws, ncols: int, accent: str, row: int = 1) -> None:
    fill = PatternFill("solid", fgColor=accent.lstrip("#").upper())
    for i in range(1, ncols + 1):
        c = ws.cell(row=row, column=i)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = fill
        c.alignment = Alignment(wrap_text=True, vertical="center")


def _widths(ws, cols: list[str], rows: list[list[Any]]) -> None:
    for i, name in enumerate(cols, start=1):
        longest = max([len(str(name))] + [len(str(r[i - 1])) for r in rows if r[i - 1] is not None])
        width = max(10, min(60, longest + 2))
        ws.column_dimensions[get_column_letter(i)].width = width
        if longest + 2 >= 60:
            for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                for c in row:
                    c.alignment = Alignment(wrap_text=True, vertical="top")


def _data_sheet(wb: Workbook, name: str, cols: list[str], rows: list[list[Any]], accent: str) -> None:
    ws = wb.create_sheet(name)
    ws.append(cols)
    for r in rows:
        ws.append(r)
    _style_header(ws, len(cols), accent)
    ws.freeze_panes = "B2" if name in ("Activities", "Pipelines") else "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{max(1, len(rows) + 1)}"
    idx = {c: i for i, c in enumerate(cols)}
    for ri, r in enumerate(rows, start=2):
        fill = None
        if ("uses_onprem" in idx and r[idx["uses_onprem"]] is True) or \
                ("is_onprem" in idx and r[idx["is_onprem"]] is True):
            fill = FILL_ONPREM
        elif "possibly_unused" in idx and r[idx["possibly_unused"]] is True:
            fill = FILL_UNUSED
        elif name == "Config Table Columns" and r[idx["is_sensitive"]] is True:
            fill = FILL_SENSITIVE
        if fill:
            for ci in range(1, len(cols) + 1):
                ws.cell(row=ri, column=ci).fill = fill
        if "complexity" in idx and r[idx["complexity"]] in FILL_COMPLEXITY:
            ws.cell(row=ri, column=idx["complexity"] + 1).fill = FILL_COMPLEXITY[r[idx["complexity"]]]
        for c in PERCENT_COLUMNS & idx.keys():
            ws.cell(row=ri, column=idx[c] + 1).number_format = "0.0%"
    _widths(ws, cols, rows)


def _summary_table(ws, start_row: int, title: str, headers: list[str], rows: list[list[Any]],
                   accent: str, chart_title: str | None = None) -> int:
    ws.cell(row=start_row, column=1, value=title).font = Font(bold=True, size=12)
    hr = start_row + 1
    for i, h in enumerate(headers, start=1):
        ws.cell(row=hr, column=i, value=h)
    _style_header(ws, len(headers), accent, row=hr)
    for ri, r in enumerate(rows, start=hr + 1):
        for ci, v in enumerate(r, start=1):
            ws.cell(row=ri, column=ci, value=v)
    end = hr + len(rows)
    if chart_title and rows:
        ch = BarChart()
        ch.type = "bar"
        ch.title = chart_title
        ch.legend = None
        ch.height = max(5.0, 0.55 * len(rows) + 2)
        ch.width = 16
        ch.add_data(Reference(ws, min_col=len(headers), min_row=hr, max_row=end), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=hr + 1, max_row=end))
        ch.y_axis.majorGridlines = None
        ws.add_chart(ch, f"E{start_row}")
        rows_needed = int(ch.height / 0.5) + 1
        end = max(end, start_row + rows_needed)
    return end + 2


def write_excel(path: Path, m: Metrics, sheets: dict[str, tuple[list[str], list[list[Any]]]],
                warnings: WarningsLog, opts: ReportOptions) -> None:
    """Write ADF_Discovery_Report.xlsx with all sheets in the required order."""
    accent = opts.accent_color or "#1F4E79"
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    header = [("ADF Discovery Report", None), ("Client", opts.client_name), ("Project", opts.project_name),
              ("Scan date", m.scan_timestamp), ("Prepared by", opts.prepared_by),
              ("Classification", opts.classification)]
    ws.cell(row=1, column=1, value="ADF Discovery Report").font = Font(bold=True, size=16,
                                                                     color=accent.lstrip("#").upper())
    for i, (k, v) in enumerate(header[1:], start=2):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v or "")
    row = 8
    ws.cell(row=row, column=1, value="Key indicators").font = Font(bold=True, size=12)
    ws.cell(row=row + 1, column=1, value="Metric")
    ws.cell(row=row + 1, column=2, value="Value")
    _style_header(ws, 2, accent, row=row + 1)
    r = row + 2
    for label, value, is_pct in m.kpis():
        ws.cell(row=r, column=1, value=label)
        c = ws.cell(row=r, column=2, value=value / 100.0 if is_pct else value)
        c.number_format = "0%" if is_pct else "#,##0"
        r += 1
    r += 1
    ws.cell(row=r, column=1, value="Key findings").font = Font(bold=True, size=12)
    r += 1
    for i, f in enumerate(key_findings(m), start=1):
        ws.cell(row=r, column=1, value=f"{i}. {f}")
        r += 1
    r += 1
    types = [[a, c] for a, c in m.activity_types[:15]]
    r = _summary_table(ws, r, "Activity types (top 15)", ["Activity type", "Count"], types, accent,
                       "Activities by type")
    r = _summary_table(ws, r, "Connection categories", ["Category", "Linked services"],
                       [[a, c] for a, c in m.categories], accent, "Linked services by category")
    r = _summary_table(ws, r, "Complexity distribution", ["Complexity", "Pipelines"],
                       [[k, m.complexity[k]] for k in ("Low", "Medium", "High")], accent, "Pipelines by complexity")
    _summary_table(ws, r, "Top 10 pattern candidates", ["Fingerprint", "Pipelines"],
                   [[p["fingerprint_text"][:MAX_CELL], p["pipeline_count"]] for p in m.top10], accent,
                   "Pipelines per pattern")
    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["B"].width = 16
    for row_cells in ws.iter_rows(min_row=1, max_col=1):
        for c in row_cells:
            c.alignment = Alignment(wrap_text=True, vertical="top")

    for name in ("Pattern Candidates", "Pipelines", "Activities", "Connections", "Triggers", "Fingerprints",
                 "Config Tables", "Config Table Columns"):
        cols, rows = sheets[name]
        _data_sheet(wb, name, cols, rows, accent)
    wrows = [[w.object_type, w.object_name, w.pipeline_name, w.message[:MAX_CELL]] for w in warnings.items]
    _data_sheet(wb, "Warnings", WARNING_COLUMNS, wrows, accent)

    rm = wb.create_sheet("Read Me")
    rm.append(["Section", "Name", "Description"])
    for s, d in SHEET_PURPOSE:
        rm.append(["Sheet", s, d])
    for name in list(sheets) + ["Warnings"]:
        cols = sheets[name][0] if name in sheets else WARNING_COLUMNS
        for c in cols:
            rm.append([f"Columns: {name}", c, COLUMN_DOCS.get(c, "")])
    for k, v in COMPLEXITY_RULES:
        rm.append(["Complexity rule", k, v])
    for k, v in CATEGORY_DEFINITIONS:
        rm.append(["Connection category", k, v])
    _style_header(rm, 3, accent)
    rm.freeze_panes = "A2"
    rm.auto_filter.ref = f"A1:C{rm.max_row}"
    rm.column_dimensions["A"].width = 30
    rm.column_dimensions["B"].width = 28
    rm.column_dimensions["C"].width = 90

    wb.properties.title = "ADF Discovery Report"
    wb.properties.creator = opts.prepared_by or "ADF Discovery Agent"
    wb.properties.subject = opts.project_name
    # Build in memory, then write once: some mounted/network filesystems do not support zip seeks.
    buf = io.BytesIO()
    wb.save(buf)
    Path(path).write_bytes(buf.getvalue())
