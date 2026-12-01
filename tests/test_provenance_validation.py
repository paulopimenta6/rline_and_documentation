from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rline_pipeline import PipelineValidationError, classify_evidence, load_case_results
from rline_pipeline.provenance import sha256_file, verify_baseline_manifest
from rline_pipeline.provenance import _RUN_FILES, verify_run_manifest, write_run_seal

ROOT = Path(__file__).resolve().parents[1]


def test_sealed_run_survives_copy_and_detects_profile_changes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    for name in _RUN_FILES | {"config.json"}:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    write_run_seal(source, source / "config.json")
    destination = tmp_path / "relocated"
    shutil.copytree(source, destination)
    record = verify_run_manifest(source)
    assert verify_run_manifest(destination) == record
    profile = destination / "rodada_aermod/ONSITE.PFL"
    profile.write_text("alterado")
    with pytest.raises(PipelineValidationError, match="hash.*ONSITE.PFL"):
        verify_run_manifest(destination)
    profile.unlink()
    with pytest.raises(PipelineValidationError, match="ONSITE.PFL"):
        verify_run_manifest(destination)
    del record["files"]["rodada_aermod/ONSITE.PFL"]
    (destination / "rodada-manifest.json").write_text(json.dumps(record))
    with pytest.raises(PipelineValidationError, match="inventario"):
        verify_run_manifest(destination)


def test_failed_publication_restores_complete_set(tmp_path, monkeypatch):
    from rline_pipeline import _io

    source = tmp_path / "new"
    source.write_text("new")
    first, second = tmp_path / "first", tmp_path / "second"
    second.write_text("old")
    calls = 0
    def fail_after_second_install(directory):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("sync failed")
    monkeypatch.setattr(_io, "_sync_directory", fail_after_second_install)
    with pytest.raises(OSError, match="sync failed"):
        _io.publish_file_set([(source, first), (source, second)])
    assert not first.exists()
    assert second.read_text() == "old"
    assert set(tmp_path.iterdir()) == {source, second}


def _write_manifest_root(tmp_path: Path) -> tuple[Path, Path]:
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (tmp_path / "Caso_Pipeline").mkdir()
    shared = tmp_path / "Caso_Pipeline/met.sfc"
    shared.write_text("shared\n", encoding="utf-8")
    case = tmp_path / "casos/example"
    case.mkdir(parents=True)
    output = case / "result.txt"
    output.write_text("result\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "evidence_class": "legacy-baseline",
        "files": {"result.txt": sha256_file(output)},
        "shared_inputs": {
            "meteorology_sfc": {
                "path": "Caso_Pipeline/met.sfc",
                "sha256": sha256_file(shared),
            }
        },
    }
    (case / "baseline-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return case, output


def test_baseline_manifest_detects_tampering(tmp_path: Path) -> None:
    case, output = _write_manifest_root(tmp_path)
    assert verify_baseline_manifest(case)["meteorology_sfc"].name == "met.sfc"

    output.write_text("tampered\n", encoding="utf-8")
    with pytest.raises(PipelineValidationError, match="hash da baseline diverge"):
        verify_baseline_manifest(case)


@pytest.mark.parametrize(("key", "value"), [
    ("schema_version", 0), ("evidence_class", "model_intercomparison"),
    ("files", {}), ("files", {"result.txt": None}), ("files", {"missing": "a" * 64}),
    ("shared_inputs", {}), ("shared_inputs", {"meteorology_sfc": 42}),
    ("shared_inputs", {"meteorology_sfc": {"path": "met.sfc"}}),
    ("shared_inputs", {"meteorology_sfc": {"path": "missing", "sha256": "a" * 64}}),
])
def test_incomplete_historical_evidence_is_rejected(tmp_path, key, value):
    case, _ = _write_manifest_root(tmp_path)
    path = case / "baseline-manifest.json"
    data = json.loads(path.read_text())
    data[key] = value
    path.write_text(json.dumps(data))
    with pytest.raises(PipelineValidationError):
        verify_baseline_manifest(case)


@pytest.mark.parametrize("missing", ["config.json", "rodada_rline/Output_Road_Numerical.csv", "meteorology_pfl"])
def test_configured_baseline_cannot_omit_an_input_or_result(tmp_path, case_paths, missing):
    source = case_paths["caso1_referencia"]
    case = tmp_path / "casos" / source.name
    shutil.copytree(source, case)
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "Caso_Pipeline").mkdir()
    path = case / "baseline-manifest.json"
    data = json.loads(path.read_text())
    del data["shared_inputs" if missing == "meteorology_pfl" else "files"][missing]
    path.write_text(json.dumps(data))
    with pytest.raises(PipelineValidationError, match="sem hash"):
        verify_baseline_manifest(case)


def test_baseline_manifest_rejects_path_escape(tmp_path: Path) -> None:
    case, _output = _write_manifest_root(tmp_path)
    manifest_path = case / "baseline-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"] = {"../outside.txt": "0" * 64}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(PipelineValidationError, match="escapa da raiz"):
        verify_baseline_manifest(case)


def test_evidence_policy_keeps_cross_model_results_descriptive() -> None:
    classes = classify_evidence()
    assert classes == {
        "software_regression": "gate",
        "model_intercomparison": "descriptive",
        "field_validation": "descriptive",
    }


def test_case_loader_rejects_unknown_evidence_mode() -> None:
    with pytest.raises(PipelineValidationError, match="evidence_mode"):
        load_case_results(ROOT / "casos/caso1_referencia", evidence_mode="implicit")
