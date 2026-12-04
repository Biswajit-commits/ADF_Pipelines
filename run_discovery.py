"""Run the ADF Discovery Agent with fixed settings. Edit the values below, then click Run."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

# ---- Settings -------------------------------------------------------------
INPUT_FOLDER = "."                       # ADF repo root (contains pipeline/, dataset/, ...)
OUTPUT_FOLDER = "adf_discovery_output"   # where reports are written
CLIENT_NAME = "LuluLemon"
PROJECT_NAME = "ADF Migration Discovery"
PREPARED_BY = ""
CLASSIFICATION = "Confidential"
SOURCE_METADATA = ""                     # folder of DBA-returned metadata CSVs, or "" for none
FOLDERS_CONFIG = ""                      # custom folders.json if the repo uses other folder names, "" = default
FORMATS = "csv,md,html,xlsx"
# ---------------------------------------------------------------------------

try:
    ROOT = Path(__file__).resolve().parent
except NameError:  # Workspace kernel may not define __file__
    ROOT = Path.cwd()
    for candidate in (Path.cwd(), Path("/workspace")):
        if (candidate / "adf_discovery_agent").is_dir():
            ROOT = candidate
            break

sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# The Excel report needs openpyxl. Try to install it; if that is not possible
# (for example no internet access on the compute service), skip only the Excel report.
formats = [f.strip() for f in FORMATS.split(",") if f.strip()]
if "xlsx" in formats and importlib.util.find_spec("openpyxl") is None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "openpyxl"], check=False)
    importlib.invalidate_caches()
    if importlib.util.find_spec("openpyxl") is None:
        print("openpyxl is not available; skipping ADF_Discovery_Report.xlsx")
        formats.remove("xlsx")

from adf_discovery_agent.__main__ import main  # noqa: E402

args = ["scan", "--input", INPUT_FOLDER, "--output", OUTPUT_FOLDER, "--formats", ",".join(formats),
        "--project-name", PROJECT_NAME, "--classification", CLASSIFICATION,
        "--client-name", CLIENT_NAME, "--prepared-by", PREPARED_BY]
if SOURCE_METADATA:
    args += ["--source-metadata", SOURCE_METADATA]
if FOLDERS_CONFIG:
    args += ["--folders", FOLDERS_CONFIG]

main(args)
