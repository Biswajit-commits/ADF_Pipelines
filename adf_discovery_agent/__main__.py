"""Command-line entry point: python -m adf_discovery_agent scan --input <repo> --output <dir>."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .config_tables import identify_config_tables
from .fingerprint import assign_levels, build_fingerprints
from .inventory import build_inventory
from .loader import OBJECT_TYPES, load_folders_config, load_repo
from .metrics import compute_metrics
from .report import ReportOptions, write_all_csv, write_summary_md
from .report_html import COMPLEXITY_TEXT, write_html_report
from .resolver import Resolver
from .source_metadata import load_metadata, run_live_metadata, write_metadata_request, write_source_ddl
from .warnings_log import WarningsLog

CONFIG_DIR = Path(__file__).parent / "config"
REPORT_FORMATS = {"csv", "md", "html", "xlsx"}
log = logging.getLogger("adf_discovery_agent")


def _load_json(path: Path) -> Any:
    """Load a JSON config file."""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def run_scan(input_path: str | Path, output_path: str | Path, labels_path: Optional[str] = None,
             categories_path: Optional[str] = None, formats: Optional[set[str]] = None,
             options: Optional[ReportOptions] = None, source_metadata: Optional[str] = None,
             live_metadata: Optional[str] = None, export_config_data: bool = False,
             folders_path: Optional[str] = None) -> dict[str, Any]:
    """Run a full scan and write all outputs. Returns the data rows, metrics and warnings."""
    formats = formats or set(REPORT_FORMATS)
    options = options or ReportOptions()
    out = Path(output_path)
    out.mkdir(parents=True, exist_ok=True)
    labels = _load_json(Path(labels_path) if labels_path else CONFIG_DIR / "labels.json")
    categories = _load_json(Path(categories_path) if categories_path else CONFIG_DIR / "categories.json")
    complexity = _load_json(CONFIG_DIR / "complexity.json")
    warnings = WarningsLog()

    repo = load_repo(input_path, warnings, load_folders_config(folders_path), exclude=[out])
    resolver = Resolver(repo, categories, warnings)
    resolver.resolve_all()
    for pl in repo.pipelines.values():
        assign_levels(pl.activities, warnings, pl.name)
    data = build_inventory(repo, resolver, labels, complexity, warnings)
    onprem = {p["pipeline_name"]: p["uses_onprem"] for p in data["pipelines"]}
    data["fingerprints"], data["patterns"] = build_fingerprints(list(repo.pipelines.values()), labels, onprem)

    cfg_rows = identify_config_tables(repo, warnings)
    column_rows: list[dict[str, Any]] = []
    metadata_folder = Path(source_metadata) if source_metadata else None
    if live_metadata:
        metadata_folder = run_live_metadata(Path(live_metadata), cfg_rows, out, export_config_data, warnings)
    if metadata_folder:
        column_rows = load_metadata(metadata_folder, cfg_rows, warnings)
        write_source_ddl(out, cfg_rows, column_rows)
    request_generated = write_metadata_request(out, cfg_rows)
    data["config_tables"], data["config_columns"] = cfg_rows, column_rows

    if "xlsx" in formats:
        from .report_excel import check_long_values  # openpyxl needed only for the Excel report
        check_long_values(data, warnings)
    data["warnings"] = warnings.rows
    scan = {"input_path": str(input_path), "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "version": __version__}
    counts = {"datasets": len(repo.datasets), "integration_runtimes": len(repo.integration_runtimes),
              "dataflows": len(repo.dataflows)}
    metrics = compute_metrics(data, counts, scan, request_generated)

    write_all_csv(out, data)
    if "md" in formats:
        write_summary_md(out / "summary.md", metrics)
    if "html" in formats:
        write_html_report(out / "ADF_Discovery_Report.html", metrics, data, options, categories)
    if "xlsx" in formats:
        from .report_excel import write_excel_report
        write_excel_report(out / "ADF_Discovery_Report.xlsx", metrics, data, options, categories, COMPLEXITY_TEXT)
    return {"data": data, "metrics": metrics, "warnings": warnings, "repo": repo}


def print_coverage(coverage: dict[str, Any]) -> None:
    """Print which folders were read for each object type and how many files were loaded."""
    print("  Folder coverage:")
    for t in OBJECT_TYPES:
        c = coverage.get(t, {})
        where = ", ".join(c.get("folders", [])) or "NOT FOUND (looked for: " + ", ".join(c.get("missing", [])) + ")"
        skipped = f", {c['skipped']} skipped" if c.get("skipped") else ""
        print(f"    {t:<20} {c.get('loaded', 0):>5} loaded{skipped}  from {where}")
    if coverage.get("unmapped"):
        print(f"    {coverage['unmapped']} JSON file(s) outside mapped folders were not loaded; see warnings.csv")


def main(argv: Optional[list[str]] = None) -> int:
    """Parse arguments and run the requested command."""
    parser = argparse.ArgumentParser(prog="adf_discovery_agent", description="ADF Discovery Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan", help="Scan an ADF Git repository")
    s.add_argument("--input", required=True, help="ADF repository root")
    s.add_argument("--output", required=True, help="Output folder")
    s.add_argument("--labels")
    s.add_argument("--categories")
    s.add_argument("--folders", help="folders.json mapping of object types to folder names")
    s.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"])
    s.add_argument("--formats", default="csv,md,html,xlsx")
    s.add_argument("--client-name", default="")
    s.add_argument("--project-name", default="ADF Migration Discovery")
    s.add_argument("--prepared-by", default="")
    s.add_argument("--classification", default="Confidential")
    s.add_argument("--logo")
    s.add_argument("--accent-color", default="#1F4E79")
    s.add_argument("--source-metadata")
    s.add_argument("--live-metadata")
    s.add_argument("--export-config-data", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level), format="%(levelname)s %(message)s")
    formats = {f.strip().lower() for f in args.formats.split(",") if f.strip()}
    bad = formats - REPORT_FORMATS
    if bad:
        parser.error(f"Unknown format(s): {', '.join(sorted(bad))}")
    if args.export_config_data and not args.live_metadata:
        parser.error("--export-config-data requires --live-metadata")
    opts = ReportOptions(args.client_name, args.project_name, args.prepared_by, args.classification, args.logo,
                         args.accent_color)
    res = run_scan(args.input, args.output, args.labels, args.categories, formats | {"csv"}, opts,
                   args.source_metadata, args.live_metadata, args.export_config_data, args.folders)
    m = res["metrics"]
    print("ADF Discovery Agent v" + __version__)
    print(f"  Pipelines:           {m.pipeline_count:,}")
    print(f"  Activities:          {m.activity_count:,}")
    print(f"  Linked services:     {len(res['data']['connections']):,}")
    print(f"  Triggers:            {len(res['data']['triggers']):,}")
    print(f"  Distinct fingerprints: {m.distinct_fingerprints:,}")
    print(f"  Warnings:            {m.warnings_total:,}")
    print(f"  Output folder:       {Path(args.output).resolve()}")
    print_coverage(res["repo"].coverage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
