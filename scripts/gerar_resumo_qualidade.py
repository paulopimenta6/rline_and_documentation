#!/usr/bin/env python3
"""Generate the machine-readable data contract for the quality dashboard."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Sequence

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rline_pipeline import (  # noqa: E402
    PipelineValidationError,
    calculate_metrics,
    load_case_results,
    load_validation_policy,
    verify_baseline_manifest,
)
from rline_pipeline.provenance import sha256_file  # noqa: E402
from scripts.scientific_regression import CASES, EXPECTED_CONFIGURED_CASES, _git_state  # noqa: E402

DEFAULT_OUTPUT = ROOT / "build" / "reports" / "quality-summary.json"
SUMMARY_SCHEMA = ROOT / "rline_pipeline" / "schemas" / "quality-summary-v2.schema.json"


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _attach_measurements(
    summary: dict, coverage: Path | None, coverage_commit: str | None, regression: Path | None
) -> None:
    indicators = summary["indicators"]
    evidence = summary["provenance"]
    revision = evidence["git"]["revision"]
    if coverage is not None:
        if not revision or coverage_commit != revision:
            raise PipelineValidationError(
                "cobertura: informe o commit de origem correspondente ao HEAD"
            )
        report = json.loads(coverage.read_text(encoding="utf-8"))
        totals = report["totals"]
        lines, covered = totals["num_statements"], totals["covered_lines"]
        if not isinstance(lines, int) or not isinstance(covered, int) or not 0 <= covered <= lines:
            raise PipelineValidationError("cobertura: contagens de linhas inválidas")
        indicators["python_line_coverage"] = _rate(covered, lines)
        evidence["coverage"] = {
            "revision": revision,
            "sha256": sha256_file(coverage),
            "covered_lines": covered,
            "num_statements": lines,
        }
    elif coverage_commit is not None:
        raise PipelineValidationError("--coverage-commit requer --coverage")
    if regression is None:
        return
    report = json.loads(regression.read_text(encoding="utf-8"))
    if (
        report.get("schema_version") != 2
        or report.get("status") not in ("passed", "failed")
        or not revision
        or report.get("git") != evidence["git"]
    ):
        raise PipelineValidationError("regressão incompleta ou de outra revisão/estado do Git")
    records = {r["name"]: r["corrected"] for r in report["epa_cases"]}
    expected = {spec.name: {output.filename for output in spec.outputs} for spec in CASES}
    if len(records) != len(report["epa_cases"]) or not records.keys() <= expected.keys():
        raise PipelineValidationError("regressão: experimento duplicado ou desconhecido")
    golden, deterministic = [], []
    for name, record in records.items():
        runs = record["runs"]
        if len(runs) == record["required_runs"] and len(runs) >= 2:
            golden.append(
                all(
                    set(run["comparisons"]) == expected[name]
                    and all(c["passed"] is True for c in run["comparisons"].values())
                    for run in runs
                )
            )
        repeated = record["reproducibility"]
        if repeated["assessed"] is True and isinstance(repeated["deterministic"], bool):
            deterministic.append(repeated["deterministic"])
    if len(golden) == len(expected):
        indicators["golden_conformance_rate"] = _rate(sum(golden), len(expected))
    if len(deterministic) == len(expected):
        indicators["deterministic_run_rate"] = _rate(sum(deterministic), len(expected))
    evidence["regression"] = {
        "git": report["git"],
        "sha256": sha256_file(regression),
        "experiments": sorted(records),
        "status": report["status"],
        "golden_assessed": len(golden),
        "determinism_assessed": len(deterministic),
    }


def build_quality_summary(
    cases_dir: Path,
    *,
    coverage: Path | None = None,
    coverage_commit: str | None = None,
    regression: Path | None = None,
    selected: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Evaluate all configured baselines and return a serialisable summary."""

    official = set(EXPECTED_CONFIGURED_CASES)
    expected = set(selected) if selected else official
    if not expected <= official:
        raise PipelineValidationError("seleção contém caso fora do inventário oficial")
    available = {path.parent.name for path in cases_dir.glob("*/config.json")}
    case_dirs = [cases_dir / name for name in sorted(expected & available)]
    records: list[dict[str, Any]] = []
    valid_count = 0
    manifest_count = 0
    for case_dir in case_dirs:
        record: dict[str, Any] = {
            "name": case_dir.name,
            "evidence_class": "model_intercomparison",
            "gate": False,
            "structural_status": "fail",
            "baseline_status": "fail",
        }
        try:
            verify_baseline_manifest(case_dir)
        except PipelineValidationError as error:
            record["baseline_error"] = str(error)
        else:
            record["baseline_status"] = "pass"
            manifest_count += 1

        try:
            config, _aermod, _rline, _period, merged = load_case_results(
                case_dir, evidence_mode="legacy-baseline"
            )
            record["metrics"] = calculate_metrics(merged, config)
            record["receptors"] = config.numero_receptores
            record["periods"] = config.periodos_esperados
        except PipelineValidationError as error:
            record["structural_error"] = str(error)
        else:
            record["structural_status"] = "pass"
            valid_count += 1
        records.append(record)

    total = len(expected)
    missing = sorted(expected - available)
    unexpected = sorted(available - official)
    complete = valid_count == manifest_count == total and not unexpected
    summary: dict[str, Any] = {
        "schema_version": 2,
        "structural_status": ("pass" if expected == official else "partial")
        if complete
        else "fail",
        "inventory": {
            "scope": "official" if expected == official else "subset",
            "expected": sorted(expected),
            "present": sorted(expected & available),
            "missing": missing,
            "unexpected": unexpected,
        },
        "provenance": {"git": _git_state(), "coverage": None, "regression": None},
        "policy": load_validation_policy(),
        "indicators": {
            "cases_total": total,
            "cases_structurally_valid": valid_count,
            "baselines_verified": manifest_count,
            "structural_pass_rate": _rate(valid_count, total),
            "manifest_completeness_rate": _rate(manifest_count, total),
            "python_line_coverage": None,
            "deterministic_run_rate": None,
            "golden_conformance_rate": None,
        },
        "cases": records,
        "limitations": [
            "Intercomparacoes entre modelos sao descritivas e nao sao gates de aceitacao.",
            "Indicadores nulos exigem artefatos externos da CI ou uma simulacao nova.",
            "Resultados historicos usam o RLINE standalone original; consulte o manifesto.",
        ],
    }
    _attach_measurements(summary, coverage, coverage_commit, regression)
    schema = json.loads(SUMMARY_SCHEMA.read_text(encoding="utf-8"))
    errors = sorted(
        Draft202012Validator(schema).iter_errors(summary),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        raise PipelineValidationError(f"resumo de qualidade invalido: {errors[0].message}")
    return summary


def write_quality_summary(summary: dict[str, Any], output: Path) -> None:
    """Atomically publish a quality summary."""

    output.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases-dir", type=Path, default=ROOT / "casos")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--case", choices=EXPECTED_CONFIGURED_CASES, action="append")
    parser.add_argument("--coverage", type=Path, help="JSON gerado por coverage.py")
    parser.add_argument("--coverage-commit", help="SHA completo do checkout medido pela cobertura")
    parser.add_argument(
        "--regression", type=Path, help="scientific-regression-report.json concluído"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = build_quality_summary(
            args.cases_dir,
            selected=args.case,
            coverage=args.coverage,
            coverage_commit=args.coverage_commit,
            regression=args.regression,
        )
        write_quality_summary(summary, args.output)
    except (OSError, ValueError, KeyError, TypeError, PipelineValidationError) as error:
        print(f"ERRO: {error}", file=sys.stderr)
        return 2
    print(f"Resumo de qualidade: {args.output}")
    return 1 if summary["structural_status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
