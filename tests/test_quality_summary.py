from __future__ import annotations

import json
from pathlib import Path
import pytest

from scripts.gerar_resumo_qualidade import build_quality_summary, write_quality_summary
from scripts.scientific_regression import CASES, _git_state
from rline_pipeline.errors import PipelineValidationError

ROOT = Path(__file__).resolve().parents[1]


def test_quality_summary_reports_all_verified_baselines(tmp_path: Path) -> None:
    summary = build_quality_summary(ROOT / "casos")
    output = tmp_path / "quality-summary.json"
    write_quality_summary(summary, output)
    loaded = json.loads(output.read_text(encoding="utf-8"))

    assert loaded["structural_status"] == "pass"
    assert loaded["indicators"]["cases_total"] == 4
    assert loaded["indicators"]["structural_pass_rate"] == 1.0
    assert loaded["indicators"]["manifest_completeness_rate"] == 1.0
    assert all(record["gate"] is False for record in loaded["cases"])
    assert all(record["metrics"]["fac2"] is not None for record in loaded["cases"])


def test_official_inventory_detects_missing_and_extra_cases(tmp_path: Path) -> None:
    unexpected = tmp_path / "extra/config.json"
    unexpected.parent.mkdir()
    unexpected.write_text("{}")
    result = build_quality_summary(tmp_path)
    assert result["structural_status"] == "fail"
    assert len(result["inventory"]["missing"]) == result["indicators"]["cases_total"] == 4
    assert result["inventory"]["unexpected"] == ["extra"]
    assert result["indicators"]["structural_pass_rate"] == 0
    subset = build_quality_summary(ROOT / "casos", selected=["caso1_referencia"])
    assert subset["structural_status"] == "partial"
    assert subset["inventory"]["scope"] == "subset"


def test_reported_rates_require_measurements_from_same_revision(tmp_path: Path) -> None:
    git = _git_state()
    coverage = tmp_path / "coverage.json"
    coverage.write_text(json.dumps({"totals": {"covered_lines": 7, "num_statements": 10}}))
    regression = tmp_path / "regression.json"
    experiments = []
    for case in CASES:
        comparisons = {o.filename: {"passed": case.name != "raleigh"} for o in case.outputs}
        experiments.append(
            {
                "name": case.name,
                "corrected": {
                    "required_runs": 2,
                    "runs": [{"comparisons": comparisons}] * 2,
                    "reproducibility": {"assessed": True, "deterministic": True},
                },
            }
        )
    report = {"schema_version": 2, "status": "failed", "git": git, "epa_cases": experiments}
    regression.write_text(json.dumps(report))
    result = build_quality_summary(
        tmp_path, coverage=coverage, coverage_commit=git["revision"], regression=regression
    )
    assert result["indicators"]["python_line_coverage"] == 0.7
    assert result["indicators"]["deterministic_run_rate"] == 1
    assert result["indicators"]["golden_conformance_rate"] == 0.75
    experiments.pop()
    regression.write_text(json.dumps(report))
    assert (
        build_quality_summary(tmp_path, regression=regression)["indicators"][
            "golden_conformance_rate"
        ]
        is None
    )
    report["git"] = {"revision": "stale", "dirty": False}
    regression.write_text(json.dumps(report))
    with pytest.raises(PipelineValidationError, match="revisão"):
        build_quality_summary(tmp_path, regression=regression)
    with pytest.raises(PipelineValidationError, match="commit"):
        build_quality_summary(tmp_path, coverage=coverage, coverage_commit="stale")
