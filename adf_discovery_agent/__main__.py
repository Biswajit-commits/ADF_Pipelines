"""CLI entry point: python -m adf_discovery_agent scan --input <repo> --output <dir>."""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .config_tables import CONFIG_COLUMN_COLUMNS, CONFIG_TABLE_COLUMNS, column_rows, identify_config_tables
from .fingerprint import build_fingerprints
from .inventory import (ACTIVITY_COLUMNS, CONNECTION_COLUMNS, FINGERPRINT_COLUMNS, PATTERN_COLUMNS,
                        PIPELINE_COLUMNS, TRIGGER_COLUMNS, build_inventory, onprem_pipelines)
from .loader import load_estate
from .metrics import Metrics, ReportOptions, compute_metrics
from .report import write_csv, write_summary_md
from .resolver import Resolver
from .source_metadata import load_metadata, run_live, write_request, write_source_ddl
from .warnings_log import WARNING_COLUMNS, WarningsLog

CONFIG_DIR = Path(__file__).parent / "config"
ALL_FORMATS = ("csv", "md", "html", "xlsx")
log = logging.getLogger("adf_discovery_agent")


@dataclass
class ScanResult:
    """What a scan produced (used by the CLI summary and by tests)."""

    output: Path
    metrics: Metrics
    files: list[Path]


def _load_json(path: Path | str | None, default_name: str) -> Any:
    p = Path(path) if path else CONFIG_DIR / default_name
    with open(p, encoding="utf-8-sig") as f:
        return json.load(f)


def parse_formats(value: str | None) -> set[str]:
    """Comma-separated formats; CSV is always included."""
    if not value:
        return set(ALL_FORMATS)
    wanted = {x.strip().lower() for x in value.split(",") if x.strip()}
    bad = wanted - set(ALL_FORMATS)
    if bad:
        raise SystemExit(f"Unknown format(s): {', '.join(sorted(bad))}. Choose from {', '.join(ALL_FORMATS)}.")
    return wanted | {"csv"}


def run_scan(input_path: Path, output: Path, *, labels_path: str | None = None, categories_path: str | None = None,
             complexity_path: str | None = None, formats: set[str] | None = None,
             options: ReportOptions | None = None, source_metadata: str | None = None,
             live_metadata: str | None = None, export_config_data: bool = False,
             use_sqlglot: bool | None = None, live_connect=None) -> ScanResult:
    """Run the full discovery scan and write all outputs."""
    formats = formats or set(ALL_FORMATS)
    options = options or ReportOptions()
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    scan_time = datetime.now(timezone.utc)
    warnings = WarningsLog()
    labels = _load_json(labels_path, "labels.json")
    categories = _load_json(categories_path, "categories.json")
    complexity_cfg = _load_json(complexity_path, "complexity.json")

    estate = load_estate(Path(input_path), warnings)
    resolver = Resolver(estate, categories, warnings)
    resolver.resolve_all()
    fps = build_fingerprints(estate, labels, warnings, onprem_pipelines(estate))
    inv = build_inventory(estate, resolver, fps, labels, complexity_cfg)

    tables = identify_config_tables(estate, warnings, use_sqlglot)
    if live_metadata:
        kwargs = {"connect": live_connect} if live_connect else {}
        folder = run_live(Path(live_metadata), output, tables, warnings, export_config_data, **kwargs)
        load_metadata(folder, tables, warnings)
    elif source_metadata:
        load_metadata(Path(source_metadata), tables, warnings)
    write_source_ddl(output, tables)
    request = write_request(output, tables)
    cfg_rows = [t.row() for t in tables.values()]
    col_rows = column_rows(tables)

    sheets = None
    if "xlsx" in formats:
        from .report_excel import prepare_sheets  # imported lazily: openpyxl only needed for xlsx
        sheets = prepare_sheets(inv, cfg_rows, col_rows, warnings)

    metrics = compute_metrics(estate, inv, tables, warnings, request is not None, scan_time)
    files: list[Path] = []

    def out(name: str) -> Path:
        p = output / name
        files.append(p)
        return p

    write_csv(out("pipeline_inventory.csv"), PIPELINE_COLUMNS, inv.pipelines)
    write_csv(out("activity_inventory.csv"), ACTIVITY_COLUMNS, inv.activities)
    write_csv(out("connection_inventory.csv"), CONNECTION_COLUMNS, inv.connections)
    write_csv(out("trigger_inventory.csv"), TRIGGER_COLUMNS, inv.triggers)
    write_csv(out("pipeline_fingerprints.csv"), FINGERPRINT_COLUMNS, inv.fingerprints)
    write_csv(out("pattern_candidates.csv"), PATTERN_COLUMNS, inv.patterns)
    write_csv(out("config_tables.csv"), CONFIG_TABLE_COLUMNS, cfg_rows)
    write_csv(out("config_table_columns.csv"), CONFIG_COLUMN_COLUMNS, col_rows)
    write_csv(out("warnings.csv"), WARNING_COLUMNS, warnings.rows())
    if "md" in formats:
        write_summary_md(out("summary.md"), metrics)
    if "html" in formats:
        from .report_html import write_html
        write_html(out("ADF_Discovery_Report.html"), metrics, inv, tables, warnings, options, scan_time)
    if "xlsx" in formats and sheets is not None:
        from .report_excel import write_excel
        write_excel(out("ADF_Discovery_Report.xlsx"), metrics, sheets, warnings, options)
    return ScanResult(output, metrics, files)


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for the scan command."""
    ap = argparse.ArgumentParser(prog="python -m adf_discovery_agent",
                                 description="ADF Discovery Agent: inventory, fingerprints and pattern candidates.")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan", help="Scan an ADF Git repository")
    s.add_argument("--input", required=True, help="ADF repository root")
    s.add_argument("--output", required=True, help="Output folder")
    s.add_argument("--labels", help="Override labels.json")
    s.add_argument("--categories", help="Override categories.json")
    s.add_argument("--complexity", help="Override complexity.json")
    s.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"])
    s.add_argument("--formats", help="Comma-separated: csv,md,html,xlsx (default all; CSV always produced)")
    s.add_argument("--client-name", default="")
    s.add_argument("--project-name", default="ADF Migration Discovery")
    s.add_argument("--prepared-by", default="")
    s.add_argument("--classification", default="Confidential")
    s.add_argument("--logo", default="", help="PNG or SVG logo for the HTML report")
    s.add_argument("--accent-color", default="#1F4E79")
    s.add_argument("--source-metadata", help="Folder with config table metadata returned by the client DBA")
    s.add_argument("--live-metadata", help="connections.yaml for read-only live metadata (client approval needed)")
    s.add_argument("--export-config-data", action="store_true", help="With --live-metadata, also export data")
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI main; returns the process exit code."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level), format="%(levelname)s %(message)s")
    if not re.fullmatch(r"#?[0-9A-Fa-f]{6}", args.accent_color):
        raise SystemExit("--accent-color must be a hex colour such as #1F4E79")
    accent = args.accent_color if args.accent_color.startswith("#") else "#" + args.accent_color
    if args.logo and not Path(args.logo).is_file():
        raise SystemExit(f"Logo file not found: {args.logo}")
    if args.export_config_data and not args.live_metadata:
        raise SystemExit("--export-config-data requires --live-metadata")
    if not Path(args.input).is_dir():
        raise SystemExit(f"Input folder not found: {args.input}")
    opts = ReportOptions(client_name=args.client_name, project_name=args.project_name,
                         prepared_by=args.prepared_by, classification=args.classification, logo=args.logo,
                         accent_color=accent)
    res = run_scan(Path(args.input), Path(args.output), labels_path=args.labels, categories_path=args.categories,
                   complexity_path=args.complexity, formats=parse_formats(args.formats), options=opts,
                   source_metadata=args.source_metadata, live_metadata=args.live_metadata,
                   export_config_data=args.export_config_data)
    m = res.metrics
    logging.getLogger().handlers[0].flush()
    print(f"ADF Discovery Agent v{__version__} - scan complete")
    print(f"  Pipelines:             {m.totals['pipelines']:,}")
    print(f"  Activities:            {m.totals['activities_total']:,}")
    print(f"  Linked services:       {m.totals['linked_services']:,}")
    print(f"  Triggers:              {m.totals['triggers']:,}")
    print(f"  Distinct fingerprints: {m.distinct_fingerprints:,}")
    print(f"  Warnings:              {m.warnings_total:,}")
    print(f"  Output folder:         {res.output.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
