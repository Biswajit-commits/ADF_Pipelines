"""Writes the formatted Excel client report (Section 7.10) with openpyxl.

Purpose
    Produces ADF_Discovery_Report.xlsx for clients who want to filter and analyse the
    data themselves.

Workbook layout (sheet order is fixed, see SHEET_ORDER)
    Summary              - header block, KPIs, key findings and four native bar charts.
    Data sheets          - one per CSV file (see DATA_SHEETS), with the same rows.
    Read Me              - sheet purposes, column definitions, complexity rules, categories.

Formatting on data sheets
    Accent-coloured headers, frozen header row, auto-filter, sized columns, native numbers,
    booleans and percentages, and highlighted rows (on-prem, possibly unused, sensitive)
    and complexity cells.

How it fits in
    Called by __main__.run_scan() only when "xlsx" is in --formats. openpyxl is imported
    only by this module, so the rest of the agent works without it.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import models as M
from .findings import key_findings
from .metrics import Metrics
from .report import COLUMN_DOCS, ReportOptions, cell_text
from .warnings_log import WarningsLog

# Excel allows 32,767 characters per cell; 32,000 leaves room for the truncation marker.
EXCEL_LIMIT = 32000
TRUNC_SUFFIX = "...[truncated]"
# Columns stored as percent values (12.5) in the rows but written as fractions (0.125) with a % format.
PERCENT_COLUMNS = {"percent_of_pipelines", "cumulative_percent"}
# Row and cell highlight colours: light orange, light grey, light red, and green/yellow/red for complexity.
FILL_ONPREM = PatternFill("solid", fgColor="FCE4D6")
FILL_UNUSED = PatternFill("solid", fgColor="E7E6E6")
FILL_SENSITIVE = PatternFill("solid", fgColor="F8CBAD")
FILL_COMPLEXITY = {"Low": PatternFill("solid", fgColor="C6EFCE"), "Medium": PatternFill("solid", fgColor="FFEB9C"),
                   "High": PatternFill("solid", fgColor="FFC7CE")}

# (sheet name, data key, columns, purpose)
DATA_SHEETS: list[tuple[str, str, list[str], str]] = [
    ("Pattern Candidates", "patterns", M.PATTERN_COLUMNS, "Distinct structural patterns, most common first"),
    ("Pipelines", "pipelines", M.PIPELINE_COLUMNS + ["fingerprint_id", "pattern_rank"], "One row per pipeline"),
    ("Activities", "activities", M.ACTIVITY_COLUMNS, "One row per activity, including nested activities"),
    ("Connections", "connections", M.CONNECTION_COLUMNS, "One row per linked service"),
    ("Triggers", "triggers", M.TRIGGER_COLUMNS, "One row per trigger"),
    ("Fingerprints", "fingerprints", M.FINGERPRINT_COLUMNS, "Structural fingerprint of every pipeline"),
    ("Config Tables", "config_tables", M.CONFIG_TABLE_COLUMNS, "Control tables read by Lookup activities"),
    ("Config Table Columns", "config_columns", M.CONFIG_COLUMN_COLUMNS,
     "Columns of config tables with loaded metadata; sensitive columns highlighted"),
    ("Warnings", "warnings", M.WARNING_COLUMNS, "All scan warnings"),
]
SHEET_ORDER = ["Summary"] + [s[0] for s in DATA_SHEETS] + ["Read Me"]


def _excel_value(value: Any, column: str) -> Any:
    """Convert a row value to an Excel cell value (numbers and booleans stay native).

    Native types matter: Excel can then sort, filter and sum them. Lists are joined with
    "; " for readability.
    """
    # bool is checked together with numbers but never divided: True must stay a boolean.
    if value is None:
        return None
    if isinstance(value, (bool, int, float)):
        return value / 100.0 if column in PERCENT_COLUMNS and not isinstance(value, bool) else value
    return cell_text(value, column, "; ")


def check_long_values(data: dict[str, list[dict[str, Any]]], warnings: WarningsLog) -> None:
    """Add a warning for each value that will be truncated in Excel. Run before warnings are written.

    This check runs before warnings.csv and the metrics are produced, so the truncation
    warnings appear in every report and all warning counts stay identical.
    """
    for sheet, key, cols, _ in DATA_SHEETS:
        for r in data.get(key, []):
            for c in cols:
                v = _excel_value(r.get(c), c)
                if isinstance(v, str) and len(v) > EXCEL_LIMIT:
                    warnings.add("file", "ADF_Discovery_Report.xlsx",
                                 f"Value in sheet '{sheet}', column '{c}' truncated to {EXCEL_LIMIT} characters",
                                 r.get("pipeline_name", ""))


def _header(ws: Any, row: int, headers: list[str], accent: str, col: int = 1) -> None:
    """Write a formatted header row: bold white text on the accent colour, wrapped and centred."""
    for j, h in enumerate(headers):
        cell = ws.cell(row=row, column=col + j, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=accent)
        cell.alignment = Alignment(wrap_text=True, vertical="center")


def _widths(ws: Any, columns: list[str], rows: list[list[Any]]) -> None:
    """Set column widths from the longest value (10 to 60); wrap columns that hit the maximum.

    Args:
        ws: Worksheet.
        columns: Header names (counted in the width).
        rows: The values exactly as written to the sheet.
    """
    for j, name in enumerate(columns, 1):
        longest = max([len(str(name))] + [len(str(r[j - 1])) for r in rows if r[j - 1] is not None])
        width = max(10, min(60, longest + 2))
        ws.column_dimensions[get_column_letter(j)].width = width
        if width == 60:
            for i in range(2, len(rows) + 2):
                ws.cell(row=i, column=j).alignment = Alignment(wrap_text=True, vertical="top")


def _data_sheet(wb: Workbook, title: str, columns: list[str], rows: list[dict[str, Any]], accent: str) -> None:
    """Write one formatted data sheet.

    Args:
        wb: Workbook to add the sheet to.
        title: Sheet name (cut to Excel's 31-character limit).
        columns: Column order.
        rows: Output rows; must match the corresponding CSV file row for row.
        accent: Header colour as a 6-digit hex string.
    """
    ws = wb.create_sheet(title[:31])
    _header(ws, 1, columns, accent)
    values = []
    for r in rows:
        vals = []
        for c in columns:
            v = _excel_value(r.get(c), c)
            if isinstance(v, str) and len(v) > EXCEL_LIMIT:
                v = v[:EXCEL_LIMIT] + TRUNC_SUFFIX
            vals.append(v)
        values.append(vals)
        ws.append(vals)
    # Row highlights. On-prem takes priority over "possibly unused" when both apply.
    for i, r in enumerate(rows, 2):
        fill = None
        if r.get("uses_onprem") is True or r.get("is_onprem") is True:
            fill = FILL_ONPREM
        elif r.get("possibly_unused") is True:
            fill = FILL_UNUSED
        elif title == "Config Table Columns" and r.get("is_sensitive") is True:
            fill = FILL_SENSITIVE
        if fill:
            for j in range(1, len(columns) + 1):
                ws.cell(row=i, column=j).fill = fill
        for j, c in enumerate(columns, 1):
            if c in PERCENT_COLUMNS:
                ws.cell(row=i, column=j).number_format = "0.0%"
            if c == "complexity" and r.get(c) in FILL_COMPLEXITY:
                ws.cell(row=i, column=j).fill = FILL_COMPLEXITY[r[c]]
    # Keep the first column visible on the wide Activities and Pipelines sheets.
    ws.freeze_panes = "B2" if title in ("Activities", "Pipelines") else "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(len(rows) + 1, 1)}"
    _widths(ws, columns, values)


def _summary_table(ws: Any, row: int, title: str, headers: list[str], items: list[list[Any]], accent: str,
                   chart_title: str) -> int:
    """Write a summary table with a native bar chart to its right; return the next free row.

    The chart references the table's cells, so it always shows the table's numbers.

    Args:
        ws: Summary worksheet.
        row: First row to use (title row).
        title: Table title.
        headers: Column headers; the last column holds the values to chart.
        items: Table rows.
        accent: Header colour.
        chart_title: Title of the bar chart.

    Returns:
        The next free row. At least 17 rows are reserved, because the chart (about 15 rows
        tall) must not overlap the next table.
    """
    ws.cell(row=row, column=1, value=title).font = Font(bold=True, size=12)
    _header(ws, row + 1, headers, accent)
    for i, it in enumerate(items):
        for j, v in enumerate(it):
            ws.cell(row=row + 2 + i, column=1 + j, value=v)
    if items:
        chart = BarChart()
        chart.type = "bar"  # horizontal bars
        chart.title = chart_title
        chart.legend = None
        chart.height, chart.width = 7.5, 16
        data = Reference(ws, min_col=len(headers), min_row=row + 1, max_row=row + 1 + len(items))
        cats = Reference(ws, min_col=1, min_row=row + 2, max_row=row + 1 + len(items))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.y_axis.majorGridlines = None
        ws.add_chart(chart, f"{get_column_letter(len(headers) + 2)}{row}")
    return row + max(len(items) + 3, 17)


def write_excel_report(path: Path, m: Metrics, data: dict[str, list[dict[str, Any]]], opts: ReportOptions,
                       categories: dict[str, list[str]], complexity_text: str) -> None:
    """Write ADF_Discovery_Report.xlsx.

    Args:
        path: Output file path.
        m: Shared metrics for the Summary sheet.
        data: Output rows for the data sheets.
        opts: Branding options (also used for the workbook properties).
        categories: Connection category definitions for the Read Me sheet.
        complexity_text: Plain-language complexity rules for the Read Me sheet.

    Side effects:
        Creates or overwrites ``path``.
    """
    # openpyxl expects a 6-digit hex colour without "#"; anything else falls back to the default.
    accent = (opts.accent_color or "#1F4E79").lstrip("#").upper()
    if len(accent) != 6:
        accent = "1F4E79"
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    # Summary sheet, rows 1 to 6: report header block.
    head = [("ADF Discovery Report", None), ("Client", opts.client_name), ("Project", opts.project_name),
            ("Scan date", m.scan["timestamp"]), ("Prepared by", opts.prepared_by),
            ("Classification", opts.classification)]
    for i, (k, v) in enumerate(head, 1):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True, size=16 if i == 1 else 11)
        if v is not None:
            ws.cell(row=i, column=2, value=v)
    # KPI table (same eight KPIs as the HTML executive summary), then key findings.
    row = 8
    ws.cell(row=row, column=1, value="Key metrics").font = Font(bold=True, size=12)
    _header(ws, row + 1, ["Metric", "Value"], accent)
    for i, (k, v) in enumerate(m.kpis):
        ws.cell(row=row + 2 + i, column=1, value=k)
        ws.cell(row=row + 2 + i, column=2, value=v)
    row += len(m.kpis) + 3
    ws.cell(row=row, column=1, value="Key findings").font = Font(bold=True, size=12)
    for i, f in enumerate(key_findings(m), 1):
        ws.cell(row=row + i, column=1, value=f"{i}. {f}")
    row += len(key_findings(m)) + 2

    # Summary tables, each with a chart to its right.
    row = _summary_table(ws, row, "Activity types (top 15)", ["Activity type", "Count"],
                         [list(x) for x in m.activity_type_counts[:15]], accent, "Activities by type")
    row = _summary_table(ws, row, "Connection categories", ["Category", "Linked services"],
                         [list(x) for x in m.category_counts], accent, "Linked services by category")
    row = _summary_table(ws, row, "Complexity distribution", ["Complexity", "Pipelines"],
                         [[k, n] for k, n, _ in m.complexity], accent, "Pipelines by complexity")
    _summary_table(ws, row, "Top 10 pattern candidates", ["Fingerprint", "Pipelines"],
                   [[p["fingerprint_text"], p["pipeline_count"]] for p in m.top10], accent, "Top 10 patterns")
    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["B"].width = 16

    # Data sheets. The Pipelines sheet adds fingerprint_id and pattern_rank for easy filtering.
    for title, key, cols, _ in DATA_SHEETS:
        rows = data[key]
        if key == "pipelines":
            rows = [dict(r, fingerprint_id=m.fingerprint_of.get(r["pipeline_name"], ""),
                         pattern_rank=m.pattern_rank.get(r["pipeline_name"], "")) for r in rows]
        _data_sheet(wb, title, cols, rows, accent)

    # Read Me sheet: sheet purposes, column definitions, complexity rules and categories.
    rm = wb.create_sheet("Read Me")
    r = 1
    rm.cell(row=r, column=1, value="ADF Discovery Report - Read Me").font = Font(bold=True, size=14)
    r += 2
    _header(rm, r, ["Sheet", "Purpose"], accent)
    rm.cell(row=r + 1, column=1, value="Summary")
    rm.cell(row=r + 1, column=2, value="Report header, key metrics, key findings and summary charts")
    for i, (title, _, _, purpose) in enumerate(DATA_SHEETS, 2):
        rm.cell(row=r + i, column=1, value=title)
        rm.cell(row=r + i, column=2, value=purpose)
    r += len(DATA_SHEETS) + 3
    rm.cell(row=r, column=1, value="Column definitions").font = Font(bold=True, size=12)
    r += 1
    _header(rm, r, ["Sheet", "Column", "Definition"], accent)
    for title, _, cols, _ in DATA_SHEETS:
        for c in cols:
            r += 1
            rm.cell(row=r, column=1, value=title)
            rm.cell(row=r, column=2, value=c)
            rm.cell(row=r, column=3, value=COLUMN_DOCS.get(c, ""))
    r += 2
    rm.cell(row=r, column=1, value="Complexity rules").font = Font(bold=True, size=12)
    rm.cell(row=r + 1, column=1, value=complexity_text).alignment = Alignment(wrap_text=True)
    r += 3
    rm.cell(row=r, column=1, value="Connection categories").font = Font(bold=True, size=12)
    _header(rm, r + 1, ["Category", "Linked service types"], accent)
    for i, (k, v) in enumerate(list(categories.items()) + [("other", ["Any type not listed"]),
                                                           ("unknown", ["Reference could not be resolved"])], 2):
        rm.cell(row=r + i, column=1, value=k)
        rm.cell(row=r + i, column=2, value=", ".join(v))
    rm.column_dimensions["A"].width = 24
    rm.column_dimensions["B"].width = 40
    rm.column_dimensions["C"].width = 60

    wb.properties.title = "ADF Discovery Report"
    wb.properties.creator = opts.prepared_by or "ADF Discovery Agent"
    wb.properties.subject = opts.project_name
    buf = io.BytesIO()  # write in one go; some mounted file systems do not support seek on write
    wb.save(buf)
    Path(path).write_bytes(buf.getvalue())
