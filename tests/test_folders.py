"""Folder mapping tests (config/folders.json and --folders)."""

from __future__ import annotations

import json
import shutil

import pytest

from adf_discovery_agent.__main__ import run_scan
from adf_discovery_agent.loader import load_folders_config, load_repo
from adf_discovery_agent.warnings_log import WarningsLog
from conftest import REPO

MARKER = "Microsoft.DataFactory/factories/pipelines"


def _copy_repo(tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(REPO, dst)
    return dst


def _cfg(tmp_path, **overrides):
    cfg = load_folders_config(None)
    cfg.update(overrides)
    p = tmp_path / "folders.json"
    p.write_text(json.dumps(cfg))
    return load_folders_config(p)


def _messages(w: WarningsLog) -> str:
    return "\n".join(f"{r['object_name']}: {r['message']}" for r in w.rows)


def test_default_mapping_loads_fixture_without_folder_warnings() -> None:
    w = WarningsLog()
    repo = load_repo(REPO, w)
    assert repo.coverage["pipeline"]["loaded"] == 10
    assert repo.coverage["pipeline"]["skipped"] == 1  # broken.json
    assert repo.coverage["unmapped"] == 0
    assert "not mapped" not in _messages(w) and "No pipeline folder" not in _messages(w)


def test_renamed_folder_is_reported_then_loaded_with_mapping(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    (root / "pipeline").rename(root / "Pipelines_Export")
    for f in (root / "Pipelines_Export").glob("PL_*.json"):  # give files the ADF Git type marker
        d = json.loads(f.read_text())
        d["type"] = MARKER
        f.write_text(json.dumps(d))

    w = WarningsLog()
    repo = load_repo(root, w)
    msgs = _messages(w)
    assert repo.pipelines == {}
    assert "No pipeline folder found (looked for: pipeline)" in msgs
    assert 'Pipelines_Export: Folder contains 10 pipeline file(s)' in msgs
    assert 'add "Pipelines_Export" to "pipeline" in folders.json' in msgs

    w2 = WarningsLog()
    repo2 = load_repo(root, w2, _cfg(tmp_path, pipeline=["Pipelines_Export"]))
    assert len(repo2.pipelines) == 10
    assert "not mapped" not in _messages(w2)


def test_nested_subfolders_are_read(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    sub = root / "pipeline" / "sales" / "daily"
    sub.mkdir(parents=True)
    (root / "pipeline" / "PL_Load_Sales.json").rename(sub / "PL_Load_Sales.json")
    repo = load_repo(root, WarningsLog())
    assert "PL_Load_Sales" in repo.pipelines and len(repo.pipelines) == 10


def test_case_insensitive_and_multiple_folders(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    (root / "dataset").rename(root / "DATASET")
    extra = root / "more_pipelines"
    extra.mkdir()
    d = json.loads((root / "pipeline" / "PL_Empty.json").read_text())
    d["name"] = "PL_Extra"
    (extra / "PL_Extra.json").write_text(json.dumps(d))
    repo = load_repo(root, WarningsLog(), _cfg(tmp_path, pipeline=["pipeline", "more_pipelines"]))
    assert len(repo.datasets) == 9  # found via case-insensitive match
    assert "PL_Extra" in repo.pipelines and len(repo.pipelines) == 11


def test_wrong_type_in_mapped_folder_and_duplicates(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    ds = json.loads((root / "dataset" / "DS_Blob_File.json").read_text())
    ds["type"] = "Microsoft.DataFactory/factories/datasets"
    (root / "pipeline" / "DS_Blob_File.json").write_text(json.dumps(ds))
    dup = root / "pipeline" / "copy"
    dup.mkdir()
    shutil.copy(root / "pipeline" / "PL_Empty.json", dup / "PL_Empty.json")
    w = WarningsLog()
    repo = load_repo(root, w)
    msgs = _messages(w)
    assert "'dataset' object but sits in a folder mapped to 'pipeline'" in msgs
    assert "Duplicate pipeline name 'PL_Empty'" in msgs
    assert len(repo.pipelines) == 10


def test_non_adf_json_and_other_adf_types_are_reported(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    (root / "settings.json").write_text('{"a": 1}')
    mvn = root / "managedVirtualNetwork" / "default"
    mvn.mkdir(parents=True)
    (mvn / "default.json").write_text(json.dumps(
        {"name": "default", "type": "Microsoft.DataFactory/factories/managedVirtualNetworks", "properties": {}}))
    (root / "factory").mkdir()
    (root / "factory" / "f.json").write_text("{}")  # ignored by default
    w = WarningsLog()
    repo = load_repo(root, w)
    msgs = _messages(w)
    assert "(repository root): Folder contains 1 JSON file(s) that are not ADF objects" in msgs
    assert "settings.json" in msgs
    assert "ADF 'managedvirtualnetworks' file(s)" in msgs
    assert "f.json" not in msgs
    assert repo.coverage["unmapped"] == 2


def test_ignore_list_silences(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    (root / "settings.json").write_text('{"a": 1}')
    w = WarningsLog()
    load_repo(root, w, _cfg(tmp_path, ignore=["factory", "settings.json"]))
    assert "settings.json" not in _messages(w)


def test_missing_referenced_dataset_folder_warns(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    shutil.rmtree(root / "dataset")
    shutil.rmtree(root / "trigger")
    w = WarningsLog()
    load_repo(root, w)
    msgs = _messages(w)
    assert "No dataset folder found (looked for: dataset)" in msgs
    assert "No trigger folder" not in msgs  # unreferenced folders stay INFO only


def test_bad_folders_config_is_rejected(tmp_path) -> None:
    p = tmp_path / "bad.json"
    p.write_text('{"pipelines": ["x"]}')
    with pytest.raises(SystemExit):
        load_folders_config(p)


def test_run_scan_with_folders_option_and_output_excluded(tmp_path) -> None:
    root = _copy_repo(tmp_path)
    (root / "pipeline").rename(root / "pl")
    cfg = tmp_path / "folders.json"
    cfg.write_text(json.dumps({"pipeline": ["pl"]}))
    out = root / "out"  # output inside the repo must not be reported as unmapped
    run_scan(root, out, formats={"csv"}, folders_path=str(cfg))
    res = run_scan(root, out, formats={"csv"}, folders_path=str(cfg))
    assert len(res["data"]["pipelines"]) == 10
    assert res["repo"].coverage["unmapped"] == 0
