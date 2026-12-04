"""Run the ADF Discovery Agent with fixed settings. Edit the values below, then click Run.

Purpose
    A click-to-run wrapper around ``python -m adf_discovery_agent scan``. It lets you run
    a scan from the Snowflake Workspace "Run" button (or with ``python run_discovery.py``)
    without typing command-line options.

How it works
    1. Reads the settings block below.
    2. Finds the repository root, so the agent package can be imported from any working
       directory, including the Workspace kernel.
    3. Makes sure openpyxl is available for the Excel report; if it cannot be installed,
       only the Excel report is skipped and every other output is still produced.
    4. Builds the same argument list as the command line and calls the agent's main().

Note
    adf_discovery_agent/__main__.py cannot be run directly, because it uses relative
    imports. Use this file or ``python -m adf_discovery_agent`` instead.
"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

# ---- Settings -------------------------------------------------------------
# Paths are relative to the repository root (the folder that contains this file).
INPUT_FOLDER = "."                       # ADF repo root (contains pipeline/, dataset/, ...)
OUTPUT_FOLDER = "adf_discovery_output"   # where reports are written
CLIENT_NAME = "lululemon"
PROJECT_NAME = "ADF Migration Discovery"
PREPARED_BY = ""
CLASSIFICATION = "Confidential"
SOURCE_METADATA = ""                     # folder of DBA-returned metadata CSVs, or "" for none
FOLDERS_CONFIG = ""                      # custom folders.json if the repo uses other folder names, "" = default
FORMATS = "csv,md,html,xlsx"
# ---------------------------------------------------------------------------

# Locate the repository root. When run as a script, __file__ points to this file.
# The Workspace kernel runs the code without __file__, so fall back to the current folder
# or /workspace, whichever contains the agent package.
try:
    ROOT = Path(__file__).resolve().parent
except NameError:  # Workspace kernel may not define __file__
    ROOT = Path.cwd()
    for candidate in (Path.cwd(), Path("/workspace")):
        if (candidate / "adf_discovery_agent").is_dir():
            ROOT = candidate
            break

# Make the package importable and resolve the relative paths in the settings from the root.
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# The Excel report needs openpyxl. Try to install it; if that is not possible
# (for example no internet access on the compute service), skip only the Excel report.
formats = [f.strip() for f in FORMATS.split(",") if f.strip()]
if "xlsx" in formats and importlib.util.find_spec("openpyxl") is None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "openpyxl"], check=False)

    # Refresh the import system so a package installed just now can be found.
    importlib.invalidate_caches()
    if importlib.util.find_spec("openpyxl") is None:
        print("openpyxl is not available; skipping ADF_Discovery_Report.xlsx")
        formats.remove("xlsx")

# Imported only after sys.path is set up above.
from adf_discovery_agent.__main__ import main  

# Build the same arguments the command line would receive. Optional settings are only
# passed when set, so the agent's own defaults apply otherwise.
args = ["scan", "--input", INPUT_FOLDER, "--output", OUTPUT_FOLDER, "--formats", ",".join(formats),
        "--project-name", PROJECT_NAME, "--classification", CLASSIFICATION,
        "--client-name", CLIENT_NAME, "--prepared-by", PREPARED_BY]
if SOURCE_METADATA:
    args += ["--source-metadata", SOURCE_METADATA]
if FOLDERS_CONFIG:
    args += ["--folders", FOLDERS_CONFIG]

main(args)
