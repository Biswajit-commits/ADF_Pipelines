"""Writes the self-contained HTML client report (Section 7.9). Standard library only, no external requests.

Purpose
    Produces ADF_Discovery_Report.html: a presentation-quality report that can be read in
    a browser, sent as an email attachment or printed to PDF.

Key rules
    - One self-contained file: CSS, JavaScript, charts (inline SVG) and the logo (base64)
      are all embedded, so it works offline.
    - Every value taken from ADF data is HTML-escaped (pipeline names can contain "<script>").
    - The output is plain ASCII; other characters become HTML entities.
    - A small vanilla JavaScript adds column sorting and filter boxes. The report remains
      fully readable with JavaScript disabled.
    - A print stylesheet hides controls, shows all rows and repeats table headers.
    - Activity-level detail is left out on purpose, to keep the report small; it is in the
      Excel report and CSV files.

How it fits in
    Called by __main__.run_scan(). All figures come from the shared Metrics object, so they
    match summary.md, the Excel report and the CSV files.
"""

from __future__ import annotations

import base64
import re
from html import escape
from pathlib import Path
from typing import Any, Callable, Optional

from .charts_svg import bar_chart
from .findings import key_findings
from .metrics import Metrics, fmt_num
from .report import ReportOptions, cell_text

# Report stylesheet. The accent colour is injected as the CSS variable --accent.
# The @media print block makes browser "Print to PDF" output clean.
CSS = """
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
color:#333;background:#fff;margin:0;line-height:1.45;font-size:14px}
main{max-width:1200px;margin:0 auto;padding:0 24px 24px}
header.rpt{border-bottom:4px solid var(--accent);padding:18px 24px;display:flex;gap:20px;align-items:center;
max-width:1200px;margin:0 auto}
header.rpt img{max-height:56px;max-width:180px}
header.rpt h1{margin:0;color:var(--accent);font-size:26px}
.meta{color:#555;font-size:13px}.meta span{margin-right:16px;display:inline-block}
.class{font-weight:bold;color:#a00}
h2{color:var(--accent);border-bottom:1px solid #ddd;padding-bottom:4px;margin-top:36px}
h3{margin-bottom:6px}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px;margin:16px 0}
.kpi{border:1px solid #ddd;border-top:4px solid var(--accent);border-radius:4px;padding:12px}
.kpi .v{font-size:26px;font-weight:bold;color:var(--accent)}.kpi .l{font-size:12px;color:#555}
table{border-collapse:collapse;width:100%;margin:8px 0 16px;font-size:13px}
th,td{border:1px solid #ddd;padding:5px 8px;text-align:left;vertical-align:top}
th{background:var(--accent);color:#fff}
th.sortable{cursor:pointer}
tr.onprem td{background:#fde9d9}
td.num{text-align:right}
.code{font-family:Consolas,Menlo,monospace;font-size:12px;word-break:break-word}
.muted{color:#777}
.filter{margin:4px 0;padding:5px;width:280px;max-width:100%;border:1px solid #bbb;border-radius:3px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:20px}
figure.chart{margin:8px 0}figure.chart figcaption{font-weight:bold;margin-bottom:4px}
footer.rpt{border-top:1px solid #ddd;color:#666;font-size:12px;padding:12px 24px;max-width:1200px;margin:24px auto 0}
ul.tree{margin:4px 0}
@media print{
.filter,.noprint{display:none!important}
tr.hidden{display:table-row!important}
thead{display:table-header-group}
tr,figure,.kpi{page-break-inside:avoid;break-inside:avoid}
h2{page-break-after:avoid;break-after:avoid}
body{font-size:11px}main{max-width:none;padding:0}
@page{margin:16mm 12mm}
}
"""

# Progressive enhancement only: sorting by clicking a column header, and live row filtering.
# Filter boxes start hidden (display:none) and are shown by this script, so they never
# appear when JavaScript is disabled.
JS = """
(function(){
function txt(c){return (c.getAttribute('data-v')||c.textContent||'').trim();}
document.querySelectorAll('table.sortable').forEach(function(t){
 t.querySelectorAll('th').forEach(function(th,i){
  th.classList.add('sortable');th.title='Click to sort';
  th.addEventListener('click',function(){
   var b=t.tBodies[0],rows=Array.prototype.slice.call(b.rows),asc=th.getAttribute('data-asc')!=='1';
   th.setAttribute('data-asc',asc?'1':'0');
   rows.sort(function(a,c){var x=txt(a.cells[i]),y=txt(c.cells[i]),nx=parseFloat(x.replace(/,/g,'')),
    ny=parseFloat(y.replace(/,/g,''));var r=(!isNaN(nx)&&!isNaN(ny))?nx-ny:x.localeCompare(y);return asc?r:-r;});
   rows.forEach(function(r){b.appendChild(r);});});});});
document.querySelectorAll('input.filter').forEach(function(inp){
 inp.style.display='inline-block';
 inp.addEventListener('input',function(){
  var t=document.getElementById(inp.getAttribute('data-table')),q=inp.value.toLowerCase();
  Array.prototype.forEach.call(t.tBodies[0].rows,function(r){
   var hit=r.textContent.toLowerCase().indexOf(q)>=0;r.style.display=hit?'':'none';
   r.classList.toggle('hidden',!hit);});});});
})();
"""

# Appendix glossary (term, meaning) in plain language for client readers.
GLOSSARY = [
    ("Pipeline", "A unit of orchestration in ADF that runs a set of activities."),
    ("Activity", "A single step in a pipeline, such as a copy, lookup or stored procedure call."),
    ("Linked service", "A connection definition to a data store or compute service."),
    ("Dataset", "A named reference to data (a table, file or folder) in a linked service."),
    ("Integration runtime", "The compute that runs activities; self-hosted runtimes reach on-premises systems."),
    ("Trigger", "A schedule or event that starts pipelines."),
    ("Pattern", "A group of pipelines that share the same structure once names and values are removed."),
    ("Config table", "A control table in a source database that metadata-driven pipelines read at runtime."),
]

# Plain-language version of the complexity rules (spec Section 7.1.1).
# Also used on the Excel "Read Me" sheet so both reports explain the rating the same way.
COMPLEXITY_TEXT = (
    "Each pipeline is rated Low, Medium or High with simple rules. A pipeline is High if it reads from an "
    "on-premises source, uses a complex activity type (for example data flows, SSIS, Databricks, HDInsight, "
    "Synapse, custom or unrecognised activities), has containers nested two or more levels deep, or has more than "
    "25 activities. Otherwise it is Medium if it has 8 to 25 activities, contains a container such as a loop or "
    "condition, calls other pipelines, calls an external service (web, webhook or function), or has an error "
    "handling path. All other pipelines are Low.")


def _a(value: Any) -> str:
    """Escape any ADF-derived value for HTML (including quotes, so it is safe in attributes)."""
    return escape(str(value), quote=True)


def _table(headers: list[str], rows: list[list[Any]], table_id: str = "", sortable: bool = False,
           filterable: bool = False, row_class: Optional[Callable[[int], str]] = None,
           code_cols: tuple[int, ...] = ()) -> str:
    """HTML table with optional sorting, filter box and row classes.

    Args:
        headers: Column headers.
        rows: Row values; numbers are right-aligned and formatted with fmt_num().
        table_id: Element id; required for the filter box to find its table.
        sortable: Enable click-to-sort headers (handled by JS).
        filterable: Add a filter box above the table (handled by JS).
        row_class: Optional function (row index -> CSS class), e.g. to highlight on-prem rows.
        code_cols: Column positions shown in a monospace font (e.g. fingerprint text).

    Returns:
        The table HTML, or a short "None." paragraph when there are no rows.
    """
    if not rows:
        return '<p class="muted">None.</p>'
    out = []
    if filterable and table_id:
        out.append(f'<input class="filter" style="display:none" type="search" placeholder="Filter rows..." '
                   f'data-table="{table_id}" aria-label="Filter table">')
    cls = ' class="sortable"' if sortable else ""
    tid = f' id="{table_id}"' if table_id else ""
    out.append(f"<table{tid}{cls}><thead><tr>" + "".join(f"<th>{_a(h)}</th>" for h in headers)
               + "</tr></thead><tbody>")
    for i, r in enumerate(rows):
        rc = row_class(i) if row_class else ""
        cells = []
        for j, v in enumerate(r):
            # bool is a subclass of int in Python, so it must be excluded from "numeric".
            num = isinstance(v, (int, float)) and not isinstance(v, bool)
            klass = "num" if num else ("code" if j in code_cols else "")
            shown = fmt_num(v) if num else cell_text(v, "", "; ")
            cells.append(f'<td class="{klass}">{_a(shown)}</td>' if klass else f"<td>{_a(shown)}</td>")
        out.append(f'<tr class="{rc}">' + "".join(cells) + "</tr>" if rc else "<tr>" + "".join(cells) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def _logo(path: Optional[str]) -> str:
    """Embed a PNG or SVG logo as a base64 data URI.

    A data URI keeps the report self-contained (no external image request).
    Returns an empty string when no logo is given or the file does not exist.
    """
    if not path:
        return ""
    p = Path(path)
    if not p.is_file():
        return ""
    mime = "image/svg+xml" if p.suffix.lower() == ".svg" else "image/png"
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    return f'<img src="data:{mime};base64,{data}" alt="Logo">'


def write_html_report(path: Path, m: Metrics, data: dict[str, list[dict[str, Any]]], opts: ReportOptions,
                      categories: dict[str, list[str]]) -> None:
    """Write ADF_Discovery_Report.html.

    Args:
        path: Output file path.
        m: Shared metrics (all figures shown come from here).
        data: Output rows, used for the larger tables (patterns, connections, triggers, ...).
        opts: Branding and header options.
        categories: Connection category definitions for the appendix.

    Side effects:
        Creates or overwrites ``path``.

    The report is built as a list of HTML fragments (S), one block per section in the
    order required by spec Section 7.9, and joined once at the end.
    """
    # Only accept a real hex colour, because the value is inserted into the stylesheet.
    accent = opts.accent_color if re.fullmatch(r"#[0-9A-Fa-f]{3,8}", opts.accent_color or "") else "#1F4E79"
    S: list[str] = []

    # Header block (repeated on printed pages as far as browsers allow).
    # Empty fields such as an unset client name are left out.
    meta = [("Client", opts.client_name), ("Project", opts.project_name), ("Scan date", m.scan["timestamp"]),
            ("Prepared by", opts.prepared_by)]
    S.append(f'<header class="rpt">{_logo(opts.logo)}<div><h1>ADF Discovery Report</h1><div class="meta">'
             + "".join(f"<span><b>{k}:</b> {_a(v)}</span>" for k, v in meta if v)
             + f'<span class="class">{_a(opts.classification)}</span></div></div></header><main>')

    # 1 Executive summary
    S.append('<section id="exec"><h2>1. Executive summary</h2><div class="kpis">')
    for label, value in m.kpis:
        S.append(f'<div class="kpi"><div class="v" data-kpi="{_a(label)}">{_a(fmt_num(value))}</div>'
                 f'<div class="l">{_a(label)}</div></div>')
    S.append("</div><h3>Key findings</h3><ol>" + "".join(f"<li>{_a(f)}</li>" for f in key_findings(m))
             + "</ol></section>")

    # 2 Estate composition
    types = m.activity_type_counts[:15]
    rest = sum(v for _, v in m.activity_type_counts[15:])
    if rest:
        types = types + [("Other types", rest)]
    S.append('<section id="estate"><h2>2. Estate composition</h2><div class="grid2">'
             + bar_chart("Activities by type", types, accent)
             + bar_chart("Linked services by connection category", m.category_counts, accent) + "</div></section>")

    # 3 Complexity
    S.append('<section id="complexity"><h2>3. Complexity assessment</h2><div class="grid2">'
             + bar_chart("Pipelines by complexity", [(k, n) for k, n, _ in m.complexity], accent) + "<div>"
             + "<h3>Most common complexity reasons</h3>"
             + _table(["Reason", "Pipelines"], [[r, n] for r, n in m.complexity_reasons[:15]])
             + f"</div></div><p>{_a(COMPLEXITY_TEXT)}</p></section>")

    # 4 Patterns
    top20 = data["patterns"][:20]
    S.append('<section id="patterns"><h2>4. Pattern analysis</h2><p>A structural pattern describes the shape of a '
             "pipeline: which kinds of activities it runs, what kinds of sources and targets they use, and in what "
             "order. Names, tables, paths and parameter values are ignored, so pipelines that do the same kind of "
             "work share a pattern. Pipelines that share a pattern can usually be converted with the same "
             "approach.</p>"
             + _table(["Rank", "Pattern", "Pipelines", "% of pipelines", "Cumulative %", "Example pipelines"],
                      [[p["rank"], p["fingerprint_text"], p["pipeline_count"], p["percent_of_pipelines"],
                        p["cumulative_percent"], p["example_pipelines"]] for p in top20], code_cols=(1,))
             + bar_chart("Cumulative coverage of the top 20 patterns",
                         [(f"Pattern {p['rank']}", p["cumulative_percent"]) for p in top20], accent, "%")
             + "</section>")

    # 5 Connections
    conns = data["connections"]
    S.append('<section id="connections"><h2>5. Source and target connections</h2>'
             + _table(["Name", "Type", "Category", "IR type", "On-prem", "Key Vault", "Pipelines"],
                      [[c["linked_service_name"], c["linked_service_type"], c["category"],
                        c["integration_runtime_type"], c["is_onprem"], c["uses_key_vault"], c["pipeline_count"]]
                       for c in conns], "tbl-conn", True, True, lambda i: "onprem" if conns[i]["is_onprem"] else "")
             + "</section>")

    # 6 On-prem
    S.append('<section id="onprem"><h2>6. On-premises dependencies</h2>')
    if m.onprem_pipelines:
        S.append(f"<p>{len(m.onprem_pipelines):,} pipelines ({m.onprem_pct:.1f}%) use on-premises sources through "
                 "a self-hosted integration runtime.</p>"
                 + _table(["On-prem linked service", "Pipelines using it"], [list(x) for x in m.onprem_linked_services]))
    else:
        S.append("<p>No on-premises dependencies were found.</p>")
    S.append("</section>")

    # 7 Triggers
    trigs = data["triggers"]
    S.append('<section id="triggers"><h2>7. Scheduling and triggers</h2><div class="grid2"><div><h3>By type</h3>'
             + _table(["Trigger type", "Count"], [list(x) for x in m.triggers_by_type])
             + "</div><div><h3>By runtime state</h3>"
             + _table(["Runtime state", "Count"], [list(x) for x in m.triggers_by_state]) + "</div></div>"
             + "<h3>All triggers</h3>"
             + _table(["Name", "Type", "State", "Pipelines", "Frequency", "Interval", "Time zone"],
                      [[t["trigger_name"], t["trigger_type"], t["runtime_state"], t["pipelines"], t["frequency"],
                        t["interval"], t["time_zone"]] for t in trigs], "tbl-trig", True, len(trigs) > 15)
             + "<h3>Stopped triggers</h3>"
             + ("<ul>" + "".join(f"<li>{_a(t)}</li>" for t in m.stopped_triggers) + "</ul>"
                if m.stopped_triggers else '<p class="muted">None.</p>')
             + "<h3>Event-based triggers</h3>"
             + ("<ul>" + "".join(f"<li>{_a(t)}</li>" for t in m.event_triggers) + "</ul>"
                if m.event_triggers else '<p class="muted">None.</p>') + "</section>")

    # 8 Structure
    S.append('<section id="structure"><h2>8. Pipeline structure</h2><h3>Parent and child call chains</h3>')
    if m.call_chains:
        S.append('<ul class="tree">' + "".join(
            f"<li>{_a(p)}<ul>" + "".join(f"<li>{_a(k)}</li>" for k in kids) + "</ul></li>"
            for p, kids in m.call_chains) + "</ul>")
    else:
        S.append('<p class="muted">No call chains found.</p>')
    S.append("<h3>Possibly unused pipelines</h3>"
             + ("<ul>" + "".join(f"<li>{_a(p)}</li>" for p in m.possibly_unused) + "</ul>"
                if m.possibly_unused else '<p class="muted">None.</p>') + "</section>")

    # 9 Config tables
    cfg = data["config_tables"]
    S.append('<section id="config"><h2>9. Config tables</h2><p>Config tables are control tables that '
             "metadata-driven pipelines read at runtime, for example the list of tables to load or the last loaded "
             "watermark value. They live in the source databases, not in ADF, and must be recreated in Snowflake for "
             "the converted pipelines to run.</p>"
             + _table(["Database", "Schema", "Table", "Role", "Access method", "Pipelines", "Columns", "Rows",
                       "DDL status", "Sensitive columns"],
                      [[c["database"], c["schema"], c["table"], c["roles"], c["access_methods"], c["pipelines"],
                        c["column_count"], c["row_count"], c["ddl_status"],
                        ("Yes: " + "; ".join(c["sensitive_columns"])) if c["sensitive_columns"] else ""]
                       for c in cfg], "tbl-cfg", True, len(cfg) > 15))
    if m.metadata_request_generated and m.pending_databases:
        S.append("<p><b>Metadata still needed from the client DBA</b> (see the source_metadata_request folder): "
                 + "; ".join(_a(d) for d in m.pending_databases) + ".</p>")
    S.append("</section>")

    # 10 Pipeline inventory
    pls = data["pipelines"]
    S.append('<section id="pipelines"><h2>10. Pipeline inventory</h2>'
             + _table(["Pipeline", "Folder", "Activities", "Nesting depth", "Complexity", "On-prem", "Pattern rank",
                       "Triggers"],
                      [[p["pipeline_name"], p["folder"], p["total_activity_count"], p["max_nesting_depth"],
                        p["complexity"], p["uses_onprem"], m.pattern_rank.get(p["pipeline_name"], ""), p["triggers"]]
                       for p in pls], "tbl-pl", True, True, lambda i: "onprem" if pls[i]["uses_onprem"] else "")
             + '<p class="muted">Activity-level detail is available in the Excel report and the CSV files.</p>'
             "</section>")

    # 11 Scan quality
    warns = data["warnings"]
    S.append('<section id="quality"><h2>11. Scan quality</h2>')
    if warns:
        S.append(_table(["Object type", "Warnings"], [list(x) for x in m.warnings_by_type])
                 + f"<h3>First {min(50, len(warns))} warnings</h3>"
                 + _table(["Object type", "Object", "Pipeline", "Message"],
                          [[w["object_type"], w["object_name"], w["pipeline_name"], w["message"]] for w in warns[:50]])
                 + '<p class="muted">The full list is in the Warnings sheet of the Excel report and in '
                 "warnings.csv.</p>")
    else:
        S.append("<p>The scan raised no warnings.</p>")
    S.append("</section>")

    # 12 Appendix
    S.append('<section id="appendix"><h2>12. Appendix: methodology and definitions</h2><h3>What was scanned</h3>'
             + _table(["Object", "Count"], [list(x) for x in m.totals])
             + "<h3>Connection categories</h3>"
             + _table(["Category", "Linked service types"], [[k, ", ".join(v)] for k, v in categories.items()]
                      + [["other", "Any type not listed above"], ["unknown", "Reference could not be resolved"]])
             + '<p>The suffix "-onprem" is added when the linked service uses a self-hosted integration runtime.</p>'
             + f"<h3>Complexity rules</h3><p>{_a(COMPLEXITY_TEXT)}</p><h3>Glossary</h3>"
             + _table(["Term", "Meaning"], [list(g) for g in GLOSSARY]) + "</section></main>")
    S.append(f'<footer class="rpt">{_a(opts.classification)} | Generated by ADF Discovery Agent v{_a(m.scan["version"])}'
             f" | {_a(m.scan['timestamp'])}</footer>")

    doc = ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
           "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
           f"<title>ADF Discovery Report{(' - ' + _a(opts.client_name)) if opts.client_name else ''}</title>"
           f"<style>:root{{--accent:{accent}}}{CSS}</style></head><body>" + "".join(S)
           + f"<script>{JS}</script></body></html>\n")
    # Convert any non-ASCII character to an HTML entity, as the spec requires plain ASCII.
    doc = doc.encode("ascii", "xmlcharrefreplace").decode("ascii")
    path.write_text(doc, encoding="utf-8-sig")
