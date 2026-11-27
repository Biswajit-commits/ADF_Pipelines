#!/usr/bin/env python3
"""ADF inventory framework v4: launcher for the ADF Discovery Agent package.

The inventory, fingerprint, pattern, config table and report logic now lives in the
adf_discovery_agent/ package (see its modules and config/*.json). The previous
standalone implementation is preserved unchanged in adf_inventory_framework_v3.py.

Usage:
  python adf_inventory_framework_v4.py                                   # scan this repo
  python adf_inventory_framework_v4.py --input /path/to/repo --output out_dir --client-name "Lululemon"
  python -m adf_discovery_agent scan --input <repo> --output <dir>      # equivalent
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from adf_discovery_agent.__main__ import main as agent_main  # noqa: E402

DEFAULTS = {"--input": str(HERE), "--output": str(HERE / "adf_discovery_output")}


def main(argv: list[str] | None = None) -> int:
    """Run 'scan', defaulting --input to this folder and --output to adf_discovery_output/."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "scan":
        args = args[1:]
    for flag, value in DEFAULTS.items():
        if flag not in args:
            args += [flag, value]
    return agent_main(["scan", *args])


if __name__ == "__main__":
    raise SystemExit(main())
