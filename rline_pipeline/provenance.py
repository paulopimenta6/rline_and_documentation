"""Verification helpers for immutable, versioned result baselines."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from .errors import PipelineValidationError

BASELINE_MANIFEST_FILENAME = "baseline-manifest.json"
RUN_MANIFEST = "rodada-manifest.json"
_MODEL_FILES = {
    "controles_aermod/RLINE_TEST.INP",
    "rodada_aermod/RLINE_TEST.out",
    "rodada_aermod/CONC_PLOT.PLT",
    "rodada_rline/Line_Source_Inputs.txt",
    "rodada_rline/Source_Road.txt",
    "rodada_rline/Receptor_Road.txt",
    "rodada_rline/Output_Road_Numerical.csv",
    "rodada_rline/Output_Road_Numerical_DailyAve.csv",
}
_RUN_FILES = _MODEL_FILES | {
    "rodada_aermod/RLINE_TEST.INP",
    "rodada_aermod/ONSITE.SFC",
    "rodada_aermod/ONSITE.PFL",
    "rodada_rline/ONSITE.SFC",
    "rodada_rline/avisos.txt",
    "graficos/conc_periodo_rline.png",
    "graficos/conc_aermod_vs_rline.png",
    "resumo.txt",
    "receptores.csv",
}
_CANONICAL_MET = {
    "dados_aermet/" + name
    for name in (
        "ONSITE_S1.INP",
        "ONSITE_S2.INP",
        "ONSITE.MET",
        "ONSITE.SFC",
        "ONSITE.PFL",
    )
}


def binary_variant(binary: Path) -> str:
    digest = sha256_file(binary)
    build = Path(__file__).resolve().parents[1] / "build"
    for name, relative in (
        ("v1.2 corrigido", "rline-patched/RLINEv1_2_patched.x"),
        ("v1.2 original", "rline-original/RLINEv1_2_gfortran.x"),
    ):
        candidate = build / relative
        if candidate.is_file() and sha256_file(candidate) == digest:
            return f"{name} (sha256 {digest})"
    return f"{binary.name} (sha256 {digest})"


def case_variant(directory: Path) -> str:
    if (directory / RUN_MANIFEST).is_file():
        return verify_run_manifest(directory)["rline_variant"]
    if (directory / BASELINE_MANIFEST_FILENAME).is_file():
        return "v1.2 original histórico"
    return "variante sem registro"


def write_run_seal(directory: Path, binary: Path, *, canonical: bool = False) -> None:
    from ._io import atomic_write_text

    required = _RUN_FILES | (_CANONICAL_MET if canonical else {"config.json"})
    record = {
        "schema_version": 1,
        "layout": "canonical" if canonical else "case",
        "rline_variant": binary_variant(binary),
        "files": {name: sha256_file(directory / name) for name in sorted(required)},
    }
    atomic_write_text(directory / RUN_MANIFEST, json.dumps(record, indent=2) + "\n")


def verify_run_manifest(directory: Path) -> dict[str, Any]:
    try:
        record = json.loads((directory / RUN_MANIFEST).read_text())
    except (OSError, ValueError) as error:
        raise PipelineValidationError(f"{RUN_MANIFEST}: {error}") from error
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != 1
        or record.get("layout") not in ("case", "canonical")
        or not isinstance(record.get("rline_variant"), str)
    ):
        raise PipelineValidationError(f"{RUN_MANIFEST}: formato invalido")
    required = _RUN_FILES | (_CANONICAL_MET if record["layout"] == "canonical" else {"config.json"})
    files = record.get("files")
    if not isinstance(files, dict) or required != set(files):
        raise PipelineValidationError(
            f"{RUN_MANIFEST}: inventario de arquivos incompleto ou inesperado"
        )
    for name in sorted(required):
        path = _safe_resolve(directory, name, label="arquivo da rodada")
        if sha256_file(path) != files[name]:
            raise PipelineValidationError(f"hash da rodada diverge: {name}")
    return record


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as error:
        raise PipelineValidationError(f"nao foi possivel calcular hash de {path}: {error}") from error
    return digest.hexdigest()


def _repository_root(case_dir: Path) -> Path:
    for candidate in (case_dir, *case_dir.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "Caso_Pipeline").is_dir():
            return candidate
    raise PipelineValidationError(f"raiz do repositorio nao encontrada a partir de {case_dir}")


def _safe_resolve(root: Path, relative: str, *, label: str) -> Path:
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as error:
        raise PipelineValidationError(f"{label} escapa da raiz permitida: {relative}") from error
    return candidate


def _load_manifest(path: Path) -> Mapping[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PipelineValidationError(f"manifesto de baseline invalido em {path}: {error}") from error
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        raise PipelineValidationError(f"{path}: schema_version de baseline deve ser 1")
    if raw.get("evidence_class") != "legacy-baseline":
        raise PipelineValidationError(f"{path}: evidence_class deve ser legacy-baseline")
    return raw


def verify_baseline_manifest(case_dir: str | Path) -> dict[str, Path]:
    """Verify every declared file and return resolved shared inputs by name."""

    directory = Path(case_dir).resolve()
    manifest_path = directory / BASELINE_MANIFEST_FILENAME
    manifest = _load_manifest(manifest_path)
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise PipelineValidationError(f"{manifest_path}: files deve ser um objeto nao vazio")
    configured = (directory / "config.json").is_file()
    if configured and (missing := (_MODEL_FILES | {"config.json"}) - files.keys()):
        raise PipelineValidationError(f"{manifest_path}: arquivos sem hash: {sorted(missing)}")
    for relative, expected_hash in files.items():
        if not isinstance(relative, str) or not isinstance(expected_hash, str):
            raise PipelineValidationError(f"{manifest_path}: entrada de arquivo invalida")
        path = _safe_resolve(directory, relative, label="arquivo da baseline")
        if not path.is_file():
            raise PipelineValidationError(f"arquivo da baseline ausente: {path}")
        actual_hash = sha256_file(path)
        if actual_hash != expected_hash:
            raise PipelineValidationError(
                f"hash da baseline diverge para {path}: esperado={expected_hash}, atual={actual_hash}"
            )

    repository = _repository_root(directory)
    shared = manifest.get("shared_inputs")
    if not isinstance(shared, dict) or not shared:
        raise PipelineValidationError(f"{manifest_path}: shared_inputs deve ser um objeto nao vazio")
    if configured and (missing := {"meteorology_sfc", "meteorology_pfl"} - shared.keys()):
        raise PipelineValidationError(f"{manifest_path}: meteorologia sem hash: {sorted(missing)}")
    resolved: dict[str, Path] = {}
    for name, description in shared.items():
        if not isinstance(name, str) or not isinstance(description, dict):
            raise PipelineValidationError(f"{manifest_path}: shared_input invalido")
        relative = description.get("path")
        expected_hash = description.get("sha256")
        if not isinstance(relative, str) or not isinstance(expected_hash, str):
            raise PipelineValidationError(f"{manifest_path}: shared_input {name} incompleto")
        path = _safe_resolve(repository, relative, label="input compartilhado")
        if not path.is_file() or sha256_file(path) != expected_hash:
            raise PipelineValidationError(f"input compartilhado ausente ou divergente: {path}")
        resolved[name] = path
    return resolved
