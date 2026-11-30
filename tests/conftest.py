"""Shared pytest fixtures and helpers."""

from __future__ import annotations

import copy
import csv
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

from adf_discovery_agent.__main__ import CONFIG_DIR, run_scan  # noqa: E402
from adf_discovery_agent.fingerprint import assign_levels, pipeline_fingerprint  # noqa: E402
from adf_discovery_agent.loader import load_repo, parse_activities  # noqa: E402
from adf_discovery_agent.models import Pipeline  # noqa: E402
from adf_discovery_agent.resolver import Resolver  # noqa: E402
from adf_discovery_agent.warnings_log import WarningsLog  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
REPO = FIXTURES / "repo"
METADATA = FIXTURES / "metadata"
LABELS = json.loads((CONFIG_DIR / "labels.json").read_text())
CATEGORIES = json.loads((CONFIG_DIR / "categories.json").read_text())


def read_csv(path: Path) -> list[dict[str, str]]:
    """Read an output CSV."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def pipeline_json(name: str) -> dict[str, Any]:
    """A deep copy of a fixture pipeline file."""
    return copy.deepcopy(json.loads((REPO / "pipeline" / f"{name}.json").read_text()))


def fingerprint_of(pipeline: dict[str, Any]) -> tuple[str, str]:
    """Fingerprint of a pipeline dict, resolved against the fixture repository objects."""
    w = WarningsLog()
    repo = load_repo(REPO, w)
    pl = Pipeline(name=pipeline["name"])
    pl.activities = parse_activities(pipeline["properties"]["activities"], pl.name, w)
    repo.pipelines = {pl.name: pl}
    r = Resolver(repo, CATEGORIES, w)
    r.resolve_all()
    assign_levels(pl.activities, w, pl.name)
    return pipeline_fingerprint(pl, LABELS)


@pytest.fixture(scope="session")
def scan(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Default scan of the fixture repository (no metadata)."""
    out = tmp_path_factory.mktemp("out")
    res = run_scan(REPO, out)
    res["out"] = out
    return res


@pytest.fixture(scope="session")
def scan_meta(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Scan of the fixture repository with returned metadata files."""
    out = tmp_path_factory.mktemp("out_meta")
    res = run_scan(REPO, out, source_metadata=str(METADATA))
    res["out"] = out
    return res
