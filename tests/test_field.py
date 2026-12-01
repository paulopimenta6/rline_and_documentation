from pathlib import Path
import shutil

import pandas as pd
import pytest

from rline_pipeline.field import export_field_comparisons
from rline_pipeline.errors import PipelineValidationError


def test_archived_field_comparisons(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1] / "RLINE_v1_2.Evaluation_Data/Evaluation_data"
    report = export_field_comparisons(root, tmp_path)
    results = report["experiments"]
    assert [
        (r["rows"], r["paired"], r["missing_observed"], r["date_mismatch"])
        for r in results.values()
    ] == [(392, 360, 11, 21), (217, 212, 5, 0), (1248, 1248, 0, 0)]
    cal = pd.read_csv(tmp_path / "caltrans.csv")
    assert cal.iloc[0].modelado == pytest.approx(61.1112228)
    assert cal.iloc[6].observado == (2662 + 3384 + 2909 + 2516) / 4
    assert cal.loc[~cal.data_compativel, "periodo"].unique().tolist() == [38, 39, 40]
    assert not cal.loc[~cal.data_compativel, "incluido"].any()
    assert cal.loc[cal.observado.eq(0), "incluido"].any()
    idaho = pd.read_csv(tmp_path / "idaho-falls.csv")
    first = idaho[idaho.incluido].iloc[0]
    assert first.observado == 7.576
    assert first.modelado == pytest.approx(6.8960674157)
    ral = pd.read_csv(tmp_path / "raleigh.csv")
    assert ral.iloc[0].modelado == pytest.approx(202.375088806)
    assert ral.iloc[0].observado == pytest.approx(175.99425)
    assert ral.iloc[:6].intervalo_na_hora.tolist() == [1, 1, 2, 2, 3, 3]
    assert ral.iloc[:2].estacao.tolist() == ["ORS1", "ORS2"]
    assert "README_RLINE_Raleigh.pdf" in results["raleigh"]["inputs_sha256"]


def test_negative_group_cannot_be_masked_by_other_traffic_direction(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1] / "RLINE_v1_2.Evaluation_Data/Evaluation_data"
    inputs = tmp_path / "inputs"
    shutil.copytree(root / "CALTRANS_RLINE", inputs / "CALTRANS_RLINE")
    modeled = inputs / "CALTRANS_RLINE/CALTRANS99_Output.csv"
    modeled.write_text(modeled.read_text().replace("0.963721E+04", "-99.000", 1))
    output = tmp_path / "report"
    with pytest.raises(PipelineValidationError, match="negativo"):
        export_field_comparisons(inputs, output)
    assert not output.exists()
