"""Client report tests (HTML, Excel, summary.md consistency, formats option)."""

from __future__ import annotations

import re
from html.parser import HTMLParser

import openpyxl

from adf_discovery_agent.__main__ import main
from adf_discovery_agent.report_excel import SHEET_ORDER
from conftest import REPO, read_csv

SHEET_CSV = {"Pattern Candidates": "pattern_candidates.csv", "Pipelines": "pipeline_inventory.csv",
             "Activities": "activity_inventory.csv", "Connections": "connection_inventory.csv",
             "Triggers": "trigger_inventory.csv", "Fingerprints": "pipeline_fingerprints.csv",
             "Config Tables": "config_tables.csv", "Config Table Columns": "config_table_columns.csv",
             "Warnings": "warnings.csv"}
ALL_FILES = ["pipeline_inventory.csv", "activity_inventory.csv", "connection_inventory.csv", "trigger_inventory.csv",
             "summary.md", "warnings.csv", "pipeline_fingerprints.csv", "pattern_candidates.csv",
             "ADF_Discovery_Report.html", "ADF_Discovery_Report.xlsx", "config_tables.csv",
             "config_table_columns.csv"]


def _html(scan) -> str:
    return (scan["out"] / "ADF_Discovery_Report.html").read_text(encoding="utf-8-sig")


def test_all_twelve_outputs(scan) -> None:
    for f in ALL_FILES:
        assert (scan["out"] / f).is_file(), f
    assert (scan["out"] / "source_metadata_request").is_dir()


def test_html_has_no_external_references(scan) -> None:
    html = _html(scan)
    assert "http://" not in html and "https://" not in html
    assert not re.search(r"<(script|link|img)[^>]+(src|href)=\"(?!data:)", html)
    assert html.isascii()


def test_html_parses_and_escapes(scan) -> None:
    html = _html(scan)
    errors = []

    class P(HTMLParser):
        scripts = 0

        def handle_starttag(self, tag, attrs):
            if tag == "script":
                P.scripts += 1

        def error(self, message):  # pragma: no cover
            errors.append(message)

    P().feed(html)
    assert not errors
    assert P.scripts == 1  # only the report's own inline script
    assert "<script>alert(1)</script>" not in html
    assert "PL_&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_excel_sheets_and_row_counts(scan) -> None:
    wb = openpyxl.load_workbook(scan["out"] / "ADF_Discovery_Report.xlsx")
    assert wb.sheetnames == SHEET_ORDER
    for sheet, csv_name in SHEET_CSV.items():
        ws = wb[sheet]
        assert ws.max_row - 1 == len(read_csv(scan["out"] / csv_name)), sheet
    ws = wb["Pipelines"]
    headers = [c.value for c in ws[1]]
    assert headers[-2:] == ["fingerprint_id", "pattern_rank"]
    assert ws.freeze_panes == "B2" and ws.auto_filter.ref
    col = headers.index("uses_onprem") + 1
    assert all(isinstance(ws.cell(row=i, column=col).value, bool) for i in range(2, ws.max_row + 1))
    assert len(wb["Summary"]._charts) == 4
    assert wb.properties.title == "ADF Discovery Report"


def _md_kpis(text: str) -> dict[str, float]:
    sec = text.split("### Key metrics", 1)[1].split("###", 1)[0]
    return {m.group(1): float(m.group(2).replace(",", ""))
            for m in re.finditer(r"^\| ([^|]+?) \| ([\d.,]+) \|$", sec, re.M)}


def test_kpis_identical_across_reports(scan) -> None:
    md = _md_kpis((scan["out"] / "summary.md").read_text(encoding="utf-8-sig"))
    html = {m.group(1).replace("&#x27;", "'"): float(m.group(2).replace(",", ""))
            for m in re.finditer(r'data-kpi="([^"]+)">([\d.,]+)<', _html(scan))}
    ws = openpyxl.load_workbook(scan["out"] / "ADF_Discovery_Report.xlsx")["Summary"]
    xl, r = {}, 10
    while ws.cell(row=r, column=1).value:
        xl[ws.cell(row=r, column=1).value] = float(ws.cell(row=r, column=2).value)
        r += 1
    assert len(md) == 8
    assert md == html == xl
    assert md["Pipelines"] == len(read_csv(scan["out"] / "pipeline_inventory.csv"))


def test_formats_csv_only(tmp_path) -> None:
    main(["scan", "--input", str(REPO), "--output", str(tmp_path), "--formats", "csv"])
    produced = {p.name for p in tmp_path.iterdir() if p.is_file()}
    assert "summary.md" not in produced
    assert "ADF_Discovery_Report.html" not in produced and "ADF_Discovery_Report.xlsx" not in produced
    assert {f for f in ALL_FILES if f.endswith(".csv")} <= produced


def test_findings_present(scan) -> None:
    md = (scan["out"] / "summary.md").read_text(encoding="utf-8-sig")
    findings = md.split("### Key findings", 1)[1].split("##", 1)[0]
    lines = [l for l in findings.splitlines() if re.match(r"^\d+\. ", l)]
    assert 1 <= len(lines) <= 6
    assert lines[0].startswith("1. The factory contains 10 pipelines")
