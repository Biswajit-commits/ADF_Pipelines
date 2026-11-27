"""Report tests: HTML self-containment and escaping, Excel structure, KPI consistency, formats."""
from __future__ import annotations

import re
from html.parser import HTMLParser

import openpyxl

from adf_discovery_agent.__main__ import parse_formats, run_scan
from conftest import REPO, read_csv

SHEETS = ["Summary", "Pattern Candidates", "Pipelines", "Activities", "Connections", "Triggers", "Fingerprints",
          "Config Tables", "Config Table Columns", "Warnings", "Read Me"]
SHEET_CSV = {"Pattern Candidates": "pattern_candidates.csv", "Pipelines": "pipeline_inventory.csv",
             "Activities": "activity_inventory.csv", "Connections": "connection_inventory.csv",
             "Triggers": "trigger_inventory.csv", "Fingerprints": "pipeline_fingerprints.csv",
             "Config Tables": "config_tables.csv", "Config Table Columns": "config_table_columns.csv",
             "Warnings": "warnings.csv"}
ALL_OUTPUTS = ["pipeline_inventory.csv", "activity_inventory.csv", "connection_inventory.csv",
               "trigger_inventory.csv", "summary.md", "warnings.csv", "pipeline_fingerprints.csv",
               "pattern_candidates.csv", "ADF_Discovery_Report.html", "ADF_Discovery_Report.xlsx",
               "config_tables.csv", "config_table_columns.csv"]


def html_text(res) -> str:
    return (res.output / "ADF_Discovery_Report.html").read_text(encoding="utf-8-sig")


def test_all_twelve_outputs(scan_offline):
    for name in ALL_OUTPUTS:
        assert (scan_offline.output / name).is_file(), name
    assert (scan_offline.output / "source_metadata_request").is_dir()


def test_html_has_no_external_references(scan_offline):
    text = html_text(scan_offline)
    assert "http://" not in text and "https://" not in text
    assert not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//""", text)
    assert "<link" not in text


def test_html_parses_and_escapes(scan_offline):
    text = html_text(scan_offline)

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.scripts = 0

        def handle_starttag(self, tag, attrs):
            if tag == "script":
                self.scripts += 1
    p = P()
    p.feed(text)
    p.close()
    assert p.scripts == 1  # only our own inline script
    assert "<script>alert(1)</script>" not in text
    assert "PL_&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert text.isascii()


def test_html_logo_embedded(tmp_path):
    logo = tmp_path / "logo.svg"
    logo.write_text('<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>')
    from adf_discovery_agent.metrics import ReportOptions
    res = run_scan(REPO, tmp_path / "o", formats={"csv", "html"}, options=ReportOptions(logo=str(logo)))
    assert 'src="data:image/svg+xml;base64,' in html_text(res)


def test_excel_sheets_and_row_counts(scan_offline):
    wb = openpyxl.load_workbook(scan_offline.output / "ADF_Discovery_Report.xlsx")
    assert wb.sheetnames == SHEETS
    assert all(len(s) <= 31 for s in wb.sheetnames)
    for sheet, csv_name in SHEET_CSV.items():
        assert wb[sheet].max_row - 1 == len(read_csv(scan_offline.output / csv_name)), sheet
    ws = wb["Pipelines"]
    headers = [c.value for c in ws[1]]
    assert headers[-2:] == ["fingerprint_id", "pattern_rank"]
    col = headers.index("uses_onprem")
    assert any(isinstance(r[col].value, bool) for r in ws.iter_rows(min_row=2))
    assert ws.freeze_panes == "B2" and ws.auto_filter.ref
    assert wb.properties.title == "ADF Discovery Report"
    assert wb["Summary"]._charts


def kpis_md(res) -> dict[str, int]:
    md = (res.output / "summary.md").read_text(encoding="utf-8-sig")
    sec = md.split("### Key indicators", 1)[1].split("###", 1)[0]
    out = {}
    for line in sec.splitlines():
        m = re.match(r"\|\s*(.+?)\s*\|\s*([\d,]+)%?\s*\|", line)
        if m and m.group(1) != "KPI":
            out[m.group(1)] = int(m.group(2).replace(",", ""))
    return out


def kpis_html(res) -> dict[str, int]:
    found = re.findall(r'data-kpi="([^"]+)"><div class="kpi-value">([\d,]+)%?</div>', html_text(res))
    return {k.replace("&#x27;", "'"): int(v.replace(",", "")) for k, v in found}


def kpis_xlsx(res) -> dict[str, int]:
    ws = openpyxl.load_workbook(res.output / "ADF_Discovery_Report.xlsx")["Summary"]
    out, on = {}, False
    for a, b in ws.iter_rows(min_col=1, max_col=2, values_only=True):
        if a == "Metric":
            on = True
            continue
        if on:
            if a is None:
                break
            out[a] = round(b * 100) if "(%)" in a else int(b)
    return out


def test_kpis_identical_across_reports(scan_offline):
    md, html, xl = kpis_md(scan_offline), kpis_html(scan_offline), kpis_xlsx(scan_offline)
    assert len(md) == 8
    assert md == html == xl
    assert md["Pipelines"] == len(read_csv(scan_offline.output / "pipeline_inventory.csv"))
    assert md["Distinct patterns"] == len(read_csv(scan_offline.output / "pattern_candidates.csv"))


def test_formats_csv_only(tmp_path):
    res = run_scan(REPO, tmp_path, formats=parse_formats("csv"))
    names = {p.name for p in tmp_path.iterdir() if p.is_file()}
    assert not any(n.endswith((".md", ".html", ".xlsx")) for n in names)
    assert {"pipeline_inventory.csv", "warnings.csv", "config_tables.csv"} <= names
    assert res.metrics.totals["pipelines"] == 11


def test_default_formats_all():
    assert parse_formats(None) == {"csv", "md", "html", "xlsx"}
    assert parse_formats("html") == {"csv", "html"}


def test_summary_sections(scan_offline):
    md = (scan_offline.output / "summary.md").read_text(encoding="utf-8-sig")
    order = ["## 1. Scan details", "## 2. Totals", "## 3. Activity types", "## 4. Connection categories",
             "## 5. On-prem usage", "## 6. Pipelines without triggers", "## Complexity distribution",
             "## 7. Pipeline call chains", "## 8. Fingerprint overview", "## 9. Config tables", "## 10. Warnings"]
    positions = [md.index(h) for h in order]
    assert positions == sorted(positions)


def test_warnings_csv_matches(scan_offline):
    rows = read_csv(scan_offline.output / "warnings.csv")
    assert rows and set(rows[0]) == {"object_type", "object_name", "pipeline_name", "message"}
    assert scan_offline.metrics.warnings_total == len(rows)
