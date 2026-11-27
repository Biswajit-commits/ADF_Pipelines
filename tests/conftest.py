"""Shared pytest fixtures: scans of the hand-made fixture repository."""
from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adf_discovery_agent.__main__ import run_scan  # noqa: E402
from adf_discovery_agent.metrics import ReportOptions  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
REPO = FIXTURES / "repo"
META = FIXTURES / "metadata"


def read_csv(path: Path) -> list[dict[str, str]]:
    """Read an output CSV (utf-8-sig) into dict rows."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="session")
def scan_offline(tmp_path_factory):
    """Scan without returned metadata (config tables pending)."""
    out = tmp_path_factory.mktemp("offline")
    res = run_scan(REPO, out, options=ReportOptions(client_name="Fixture Client", prepared_by="Tester"))
    return res


@pytest.fixture(scope="session")
def scan_with_metadata(tmp_path_factory):
    """Scan with the fixture DBA metadata folder."""
    out = tmp_path_factory.mktemp("withmeta")
    return run_scan(REPO, out, source_metadata=str(META))


@pytest.fixture()
def repo_copy(tmp_path):
    """A writable copy of the fixture repository."""
    dst = tmp_path / "repo"
    shutil.copytree(REPO, dst)
    return dst
