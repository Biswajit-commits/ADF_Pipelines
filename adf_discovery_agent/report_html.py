"""Self-contained HTML client report (Section 7.9). Standard library only; no external resources."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Iterable

from . import AGENT_NAME, __version__
from .charts_svg import bar_chart
from .config_tables import ConfigTable
from .findings import key_findings
from .inventory import Inventory
from .metrics import Metrics, ReportOptions, fmt_int, reason_text
from .warnings_log import WarningsLog

CATEGORY_DEFINITIONS = [
    ("file", "File and object storage: Blob, ADLS, S3, GCS, file shares, SFTP, FTP, HDFS"),
    ("db", "Operational databases: SQL Server, Azure SQL, Oracle, MySQL, PostgreSQL, Db2, SAP HANA, Sybase"),
    ("dw", "Data warehouses: Synapse, Snowflake, Redshift, BigQuery, Teradata, Netezza"),
    ("api", "REST, HTTP and OData endpoints"),
    ("nosql", "Cosmos DB, MongoDB, Table Storage, Cassandra"),
    ("saas", "SaaS applications: Salesforce, Dynamics, SAP Table/Open Hub, ServiceNow, SharePoint"),
    ("other", "Linked service types not in the category mapping"),
    ("unknown", "References that could not be resolved (missing or expression-based)"),
    ("-onprem suffix", "The connection runs through a self-hosted integration runtime (on-premises)"),
]

COMPLEXITY_RULES = [
    ("High", "Uses an on-prem source; or contains data flow, Power Query, SSIS, U-SQL, Databricks, HDInsight, "
             "Synapse notebook/Spark, Custom, Azure ML or unrecognised activities; or has containers nested two or "
             "more levels deep; or has more than 25 activities."),
    ("Medium", "Not High, and has 8 to 25 activities; or contains a container (ForEach, If, Switch, Until); or "
               "calls child pipelines; or calls web endpoints or Azure Functions; or has failure/completion paths."),
    ("Low", "None of the above."),
]

GLOSSARY = [
    ("Pipeline", "A logical group of activities that together perform a unit of work."),
    ("Activity", "One step in a pipeline, such as copying data, running a query or looping over a list."),
    ("Linked service", "A connection definition to a data store or compute service."),
    ("Dataset", "A named reference to data (a table, file or folder) reached through a linked service."),
    ("Integration runtime", "The compute that runs activities. Self-hosted runtimes reach on-premises systems."),
    ("Trigger", "A schedule or event that starts one or more pipelines."),
    ("Pattern", "A group of pipelines that have the same structure once names and values are removed."),
    ("Config table", "A control table in a source database that metadata-driven pipelines read at runtime."),
]

CSS = """
:root{--accent:%(accent)s;--text:#222;--muted:#666;--border:#d9d9d9;--soft:#f5f7fa}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
color:var(--text);background:#fff;font-size:14px;line-height:1.45}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px 40px}
header.report{border-bottom:4px solid var(--accent);padding:20px 24px;display:flex;gap:20px;align-items:center;
max-width:1180px;margin:0 auto}
header.report img{max-height:56px;max-width:180px}
header.report h1{margin:0;font-size:24px;color:var(--accent)}
.meta{color:var(--muted);font-size:13px}
.cls{display:inline-block;border:1px solid var(--accent);color:var(--accent);padding:1px 8px;border-radius:3px;
font-size:12px;font-weight:600;text-transform:uppercase}
nav.toc{margin:16px 0;padding:12px 16px;background:var(--soft);border-radius:4px}
nav.toc a{color:var(--accent);text-decoration:none;margin-right:14px;white-space:nowrap}
h2{color:var(--accent);border-bottom:1px solid var(--border);padding-bottom:4px;margin-top:36px}
h3{margin-top:22px}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px;margin:12px 0 18px}
.kpi{border:1px solid var(--border);border-top:4px solid var(--accent);border-radius:4px;padding:12px}
.kpi-value{font-size:26px;font-weight:700;color:var(--accent)}
.kpi-label{color:var(--muted);font-size:12px}
table{border-collapse:collapse;width:100%%;margin:8px 0 16px;font-size:13px}
th,td{border:1px solid var(--border);padding:5px 8px;text-align:left;vertical-align:top}
th{background:var(--accent);color:#fff;font-weight:600}
th.sortable{cursor:pointer}
tr:nth-child(even) td{background:#fafafa}
tr.onprem td{background:#fde9d9}
td.num,th.num{text-align:right}
code,.fp{font-family:Consolas,Menlo,monospace;font-size:12px;word-break:break-word}
.muted{color:var(--muted)}
.controls{margin:6px 0}
.controls input{padding:5px 8px;border:1px solid var(--border);border-radius:3px;width:280px}
.no-js .controls{display:none}
.chart{margin:8px 0 18px;max-width:760px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:24px}
@media (max-width:900px){.two{grid-template-columns:1fr}header.report{flex-direction:column;align-items:flex-start}}
footer.report{border-top:1px solid var(--border);margin-top:40px;padding-top:10px;color:var(--muted);font-size:12px}
.flag{color:#b00020;font-weight:600}
@media print{
 .controls,nav.toc{display:none !important}
 tr.hidden{display:table-row !important}
 thead{display:table-header-group}
 tr,.kpi,figure{page-break-inside:avoid;break-inside:avoid}
 h2{page-break-after:avoid;break-after:avoid}
 body{font-size:11px}
 th{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 tr.onprem td,.kpi{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 @page{margin:14mm}
}
"""

JS = """
(function(){
document.documentElement.className=document.documentElement.className.replace('no-js','js');
function val(td){var t=td.getAttribute('data-sort');if(t===null){t=td.textContent.trim();}
 var n=parseFloat(t.replace(/,/g,''));return isNaN(n)||!/^-?[\\d,.]+%?$/.test(t)?t.toLowerCase():n;}
document.querySelectorAll('table.sortable').forEach(function(tbl){
 tbl.querySelectorAll('th').forEach(function(th,i){th.classList.add('sortable');th.title='Click to sort';
  th.addEventListener('click',function(){var body=tbl.tBodies[0];var rows=Array.prototype.slice.call(body.rows);
   var asc=th.getAttribute('data-dir')!=='asc';tbl.querySelectorAll('th').forEach(function(h){h.removeAttribute('data-dir');});
   th.setAttribute('data-dir',asc?'asc':'desc');
   rows.sort(function(a,b){var x=val(a.cells[i]),y=val(b.cells[i]);if(typeof x===typeof y){return (x>y?1:x<y?-1:0)*(asc?1:-1);}
    return (typeof x==='number'?-1:1)*(asc?1:-1);});
   rows.forEach(function(r){body.appendChild(r);});});});});
document.querySelectorAll('input[data-filter]').forEach(function(inp){
 var tbl=document.getElementById(inp.getAttribute('data-filter'));
 inp.addEventListener('input',function(){var q=inp.value.toLowerCase();
  Array.prototype.forEach.call(tbl.tBodies[0].rows,function(r){var hit=r.textContent.toLowerCase().indexOf(q)>=0;
   r.style.display=hit?'':'none';r.classList.toggle('hidden',!hit);});});});
})();
"""


def e(value: Any) -> str:
    """HTML-escape any value; lists are joined with '; '."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple, set)):
        return escape("; ".join(str(v) for v in value))
    if isinstance(value, float):
        return escape(f"{value:.1f}")
    return escape(str(value))


def table(headers: list[str], rows: Iterable[list[Any]], table_id: str = "", sortable: bool = False,
          filterable: bool = False, numeric: set[int] | None = None, row_classes: list[str] | None = None,
          raw_cols: set[int] | None = None) -> str:
    """Render an HTML table; raw_cols are pre-escaped HTML."""
    numeric = numeric or set()
    raw_cols = raw_cols or set()
    rows = list(rows)
    if not rows:
        return '<p class="muted">None.</p>'
    cls = ' class="sortable"' if sortable else ""
    tid = f' id="{escape(table_id)}"' if table_id else ""
    out = []
    if filterable and table_id:
        out.append(f'<div class="controls"><input type="search" placeholder="Filter rows..." '
                   f'aria-label="Filter table" data-filter="{escape(table_id)}"></div>')
    out.append(f"<table{tid}{cls}><thead><tr>")
    out += [f'<th{" class=num" if i in numeric else ""} scope="col">{escape(h)}</th>' for i, h in enumerate(headers)]
    out.append("</tr></thead><tbody>")
    for ri, r in enumerate(rows):
        rc = row_classes[ri] if row_classes and row_classes[ri] else ""
        out.append(f'<tr class="{rc}">' if rc else "<tr>")
        for i, v in enumerate(r):
            content = v if i in raw_cols else e(v)
            out.append(f'<td class="num">{content}</td>' if i in numeric else f"<td>{content}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def _logo_tag(path: str) -> str:
    if not path:
        return ""
    p = Path(path)
    if not p.is_file():
        return ""
    mime = "image/svg+xml" if p.suffix.lower() == ".svg" else "image/png"
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    return f'<img src="data:{mime};base64,{data}" alt="Logo">'


def _top_types(m: Metrics, n: int = 15) -> list[tuple[str, float]]:
    data = [(a, float(c)) for a, c in m.activity_types[:n]]
    rest = sum(c for _, c in m.activity_types[n:])
    if rest:
        data.append(("Other types", float(rest)))
    return data


def write_html(path: Path, m: Metrics, inv: Inventory, config_tables: dict[str, ConfigTable],
               warnings: WarningsLog, opts: ReportOptions, generated: datetime | None = None) -> None:
    """Write ADF_Discovery_Report.html."""
    accent = opts.accent_color or "#1F4E79"
    gen = (generated or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S UTC")
    rank_of = {p["fingerprint_id"]: p["rank"] for p in inv.patterns}
    fp_of = {f["pipeline_name"]: f["fingerprint_id"] for f in inv.fingerprints}
    H: list[str] = []
    a = H.append
    a('<!DOCTYPE html><html lang="en" class="no-js"><head><meta charset="utf-8">'
      '<meta name="viewport" content="width=device-width, initial-scale=1">'
      f"<title>ADF Discovery Report{(' - ' + e(opts.client_name)) if opts.client_name else ''}</title>"
      f"<style>{CSS % {'accent': escape(accent)}}</style></head><body>")
    meta = [("Client", opts.client_name), ("Project", opts.project_name), ("Scan date", m.scan_timestamp),
            ("Prepared by", opts.prepared_by)]
    a(f'<header class="report">{_logo_tag(opts.logo)}<div><h1>ADF Discovery Report</h1><div class="meta">'
      + " &middot; ".join(f"{escape(k)}: {e(v)}" for k, v in meta if v)
      + f' &middot; <span class="cls">{e(opts.classification)}</span></div></div></header><div class="wrap">')
    sections = [("exec", "Executive summary"), ("estate", "Estate composition"), ("complexity", "Complexity"),
                ("patterns", "Patterns"), ("connections", "Connections"), ("onprem", "On-premises"),
                ("triggers", "Triggers"), ("structure", "Pipeline structure"), ("config", "Config tables"),
                ("pipelines", "Pipeline inventory"), ("quality", "Scan quality"), ("appendix", "Appendix")]
    a('<nav class="toc" aria-label="Contents">' + "".join(f'<a href="#{s}">{escape(t)}</a>' for s, t in sections)
      + "</nav>")

    # 1. Executive summary
    a('<section id="exec"><h2>Executive summary</h2><div class="kpis">')
    for label, value, is_pct in m.kpis():
        a(f'<div class="kpi" data-kpi="{escape(label)}"><div class="kpi-value">'
          f"{escape(Metrics.kpi_text(value, is_pct))}</div><div class=\"kpi-label\">{escape(label)}</div></div>")
    a("</div><h3>Key findings</h3><ol>" + "".join(f"<li>{e(f)}</li>" for f in key_findings(m)) + "</ol></section>")

    # 2. Estate composition
    a('<section id="estate"><h2>Estate composition</h2>')
    a(bar_chart("Activities by type (top 15)", _top_types(m), accent))
    a(bar_chart("Linked services by connection category", [(c, float(n)) for c, n in m.categories], accent))
    a("</section>")

    # 3. Complexity
    a('<section id="complexity"><h2>Complexity assessment</h2>')
    a(bar_chart("Pipelines by complexity", [(k, float(m.complexity[k])) for k in ("Low", "Medium", "High")], accent))
    a("<h3>Most common complexity reasons</h3>")
    a(table(["Reason", "Description", "Pipelines"],
            [[r, reason_text(r), fmt_int(c)] for r, c in m.complexity_reasons], numeric={2}))
    a("<p>Each pipeline is rated by simple, published rules. A pipeline is <strong>High</strong> if it reads "
      "on-premises sources, uses activity types that need a re-engineering decision (such as data flows, "
      "Databricks or SSIS), nests containers two or more levels deep, or has more than 25 activities. It is "
      "<strong>Medium</strong> if it has 8 to 25 activities, contains a loop or branch, calls other pipelines, "
      "calls external services, or has failure-handling paths. Everything else is <strong>Low</strong>. The "
      "thresholds can be tuned in the agent configuration.</p></section>")

    # 4. Patterns
    a('<section id="patterns"><h2>Pattern analysis</h2>')
    a("<p>A structural pattern describes what a pipeline does and in which order, with all names, tables, paths "
      "and parameter values removed. Pipelines that share a pattern can be converted with the same template, "
      "so a small number of patterns covering many pipelines means much of the estate can be converted in a "
      "repeatable way.</p>")
    top20 = inv.patterns[:20]
    a(table(["Rank", "Pattern", "Pipelines", "% of pipelines", "Cumulative %", "Example pipelines"],
            [[p["rank"], f'<span class="fp">{e(p["fingerprint_text"])}</span>', p["pipeline_count"],
              f'{p["percent_of_pipelines"]:.1f}', f'{p["cumulative_percent"]:.1f}', p["example_pipelines"]]
             for p in top20], table_id="tbl-patterns", sortable=True, numeric={0, 2, 3, 4}, raw_cols={1}))
    a(bar_chart("Cumulative pipeline coverage, top 20 patterns (%)",
                [(f"Pattern {p['rank']}", float(p["cumulative_percent"])) for p in top20], accent,
                value_format="{:.1f}%", max_value=100.0))
    a("</section>")

    # 5. Connections
    a('<section id="connections"><h2>Source and target connections</h2>')
    a(table(["Linked service", "Type", "Category", "Integration runtime type", "On-prem", "Key Vault",
             "Pipelines using it"],
            [[c["linked_service_name"], c["linked_service_type"], c["category"], c["integration_runtime_type"],
              c["is_onprem"], c["uses_key_vault"], c["pipeline_count"]] for c in inv.connections],
            table_id="tbl-connections", sortable=True, filterable=len(inv.connections) > 15, numeric={6},
            row_classes=["onprem" if c["is_onprem"] else "" for c in inv.connections]))
    a("</section>")

    # 6. On-prem
    a('<section id="onprem"><h2>On-premises dependencies</h2>')
    if m.onprem_pipelines:
        a(f"<p>{fmt_int(len(m.onprem_pipelines))} pipelines ({m.onprem_pct}%) use on-premises sources through "
          "a self-hosted integration runtime.</p>")
        a(table(["On-prem linked service", "Pipelines"], [[n, c] for n, c in m.onprem_linked_services],
                numeric={1}))
    else:
        a("<p>No on-premises dependencies were found.</p>")
    a("</section>")

    # 7. Triggers
    a('<section id="triggers"><h2>Scheduling and triggers</h2><div class="two"><div><h3>By type</h3>')
    a(table(["Trigger type", "Count"], [[k, v] for k, v in m.triggers_by_type], numeric={1}))
    a("</div><div><h3>By runtime state</h3>")
    a(table(["Runtime state", "Count"], [[k, v] for k, v in m.triggers_by_state], numeric={1}))
    a("</div></div><h3>All triggers</h3>")
    a(table(["Trigger", "Type", "State", "Pipelines", "Frequency", "Interval", "Time zone"],
            [[t["trigger_name"], t["trigger_type"], t["runtime_state"], t["pipelines"], t["frequency"],
              t["interval"], t["time_zone"]] for t in inv.triggers], table_id="tbl-triggers", sortable=True,
            filterable=len(inv.triggers) > 15))
    a("<h3>Stopped triggers</h3>" + (("<ul>" + "".join(f"<li>{e(t)}</li>" for t in m.stopped_triggers) + "</ul>")
                                    if m.stopped_triggers else '<p class="muted">None.</p>'))
    a("<h3>Event-based triggers</h3>" + (("<ul>" + "".join(f"<li>{e(t)}</li>" for t in m.event_triggers) + "</ul>")
                                        if m.event_triggers else '<p class="muted">None.</p>'))
    a("</section>")

    # 8. Structure
    a('<section id="structure"><h2>Pipeline structure</h2><h3>Parent and child call chains</h3>')
    if m.call_chains:
        a("<ul>" + "".join(f"<li>{e(p)}<ul>" + "".join(f"<li>{e(c)}</li>" for c in ch) + "</ul></li>"
                           for p, ch in m.call_chains) + "</ul>")
    else:
        a('<p class="muted">No top-level pipelines call child pipelines.</p>')
    a("<h3>Possibly unused pipelines</h3><p>Pipelines that are neither started by a trigger nor called by another "
      "pipeline.</p>")
    a(("<ul>" + "".join(f"<li>{e(p)}</li>" for p in m.possibly_unused) + "</ul>") if m.possibly_unused
      else '<p class="muted">None.</p>')
    a("</section>")

    # 9. Config tables
    a('<section id="config"><h2>Config tables</h2>')
    a("<p>Config tables are control tables that metadata-driven pipelines read at runtime, for example the list of "
      "tables to load or the last loaded watermark. They live in source databases rather than in ADF, and they "
      "must be recreated in Snowflake for converted pipelines to run.</p>")
    cts = list(config_tables.values())
    a(table(["Database", "Schema", "Table", "Role", "Access method", "Pipelines", "Columns", "Rows", "DDL status",
             "Sensitive columns"],
            [[t.database, t.schema, t.table, sorted(t.roles), sorted(t.access_methods), sorted(t.pipelines),
              len(t.columns) if t.ddl_status == "METADATA_LOADED" else "",
              t.row_count if t.ddl_status == "METADATA_LOADED" and t.row_count is not None else "",
              t.ddl_status,
              f'<span class="flag">{e(t.sensitive_columns)}</span>' if t.sensitive_columns else ""]
             for t in cts], table_id="tbl-config", sortable=True, filterable=len(cts) > 15, numeric={6, 7},
            raw_cols={9}))
    if m.metadata_request_generated and m.pending_databases:
        a("<p><strong>Metadata still needed from the client DBA</strong> (see <code>source_metadata_request/</code>):"
          "</p><ul>" + "".join(f"<li>{e(d)}</li>" for d in m.pending_databases) + "</ul>")
    a("</section>")

    # 10. Pipelines
    a('<section id="pipelines"><h2>Pipeline inventory</h2>')
    a(table(["Pipeline", "Folder", "Activities", "Nesting depth", "Complexity", "On-prem", "Pattern rank",
             "Triggers"],
            [[p["pipeline_name"], p["folder"], p["total_activity_count"], p["max_nesting_depth"], p["complexity"],
              p["uses_onprem"], rank_of.get(fp_of.get(p["pipeline_name"], ""), ""), p["triggers"]]
             for p in inv.pipelines], table_id="tbl-pipelines", sortable=True, filterable=True, numeric={2, 3, 6},
            row_classes=["onprem" if p["uses_onprem"] else "" for p in inv.pipelines]))
    a('<p class="muted">Activity-level detail is available in the Excel report and the CSV files.</p></section>')

    # 11. Scan quality
    a('<section id="quality"><h2>Scan quality</h2>')
    if m.warnings_total:
        a(f"<p>The scan raised {fmt_int(m.warnings_total)} warnings.</p>")
        a(table(["Object type", "Warnings"], [[k, v] for k, v in m.warnings_by_type], numeric={1}))
        a(table(["Object type", "Object", "Pipeline", "Message"],
                [[w.object_type, w.object_name, w.pipeline_name, w.message] for w in warnings.items[:50]],
                table_id="tbl-warnings", sortable=True))
        if m.warnings_total > 50:
            a('<p class="muted">Only the first 50 warnings are shown. The full list is in the Excel report '
              "(Warnings sheet) and warnings.csv.</p>")
    else:
        a("<p>The scan completed without warnings.</p>")
    a("</section>")

    # 12. Appendix
    a('<section id="appendix"><h2>Appendix: methodology and definitions</h2><h3>What was scanned</h3>')
    a(table(["ADF folder", "Objects"], [[k, v] for k, v in m_folders(m, inv)], numeric={1}))
    a("<h3>Connection categories</h3>" + table(["Category", "Definition"], [list(x) for x in CATEGORY_DEFINITIONS]))
    a("<h3>Complexity rules</h3>" + table(["Rating", "Rule"], [list(x) for x in COMPLEXITY_RULES]))
    a("<h3>Glossary</h3>" + table(["Term", "Meaning"], [list(x) for x in GLOSSARY]))
    a("</section>")
    a(f'<footer class="report">{e(opts.classification)} &middot; Generated by {escape(AGENT_NAME)} v{__version__} '
      f"&middot; {escape(gen)}</footer></div><script>{JS}</script></body></html>")
    text = "".join(H).encode("ascii", "xmlcharrefreplace").decode("ascii")
    path.write_text(text, encoding="utf-8-sig")


def m_folders(m: Metrics, inv: Inventory) -> list[tuple[str, int]]:
    """Folder object counts for the appendix (taken from the shared totals)."""
    t = m.totals
    return [("pipeline", t["pipelines"]), ("dataset", t["datasets"]), ("linkedService", t["linked_services"]),
            ("integrationRuntime", t["integration_runtimes"]), ("trigger", t["triggers"]),
            ("dataflow", t["dataflows"])]
