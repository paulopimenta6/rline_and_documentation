from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from rline_pipeline import (
    PipelineValidationError,
    calculate_metrics,
    load_case_config,
    merge_one_to_one,
    parse_aermod,
    parse_rline,
    validate_aermod_completion,
    validate_rline_output,
)
from rline_pipeline.plotting import concentration_pivot


def _rline_text(*, include_last: bool = True, valid_header: bool = True) -> str:
    column_header = (
        " Year, Julian_Day, Hour, X-Coordinate, Y-Coordinate, Z-Coordinate, C_HWY,"
        if valid_header
        else " Year, Day, Hour, X, Y, Z, Concentration,"
    )
    header = [
        "RLINEv1_2",
        "SOURCE FILE: Source.txt (1 Sources)",
        "RECEPTOR FILE: Receptor.txt (2 Receptors)",
        "SURFACE FILE: met.sfc",
        "Error Limit: 1.000E-03",
        "Displacement Height: 5.000*z0",
        "Concentrations from: Plume and Meander",
        "Roadway configurations used: N",
        "Roadway #Lanes Option: Y",
        "Integraton option: Numerical",
        " ",
        column_header,
    ]
    rows = [
        "1988,61,1,0.0,0.0,0.0,1.0, ",
        "1988,61,1,1.0,0.0,0.0,2.0, ",
        "1988,61,2,0.0,0.0,0.0,3.0, ",
        "1988,61,2,1.0,0.0,0.0,4.0, ",
    ]
    if not include_last:
        rows.pop()
    return "\n".join(header + rows) + "\n"


def test_parser_keeps_real_last_rline_row(real_results: dict[str, tuple]) -> None:
    _config, _aermod, rline, _period, _merged = real_results["caso1_referencia"]

    assert len(rline) == 806 * 120
    last = rline.iloc[-1]
    assert (int(last["Year"]), int(last["JD"]), int(last["Hour"])) == (1988, 65, 24)
    assert (last["X"], last["Y"], last["C"]) == pytest.approx((1000.0, 300.0, 199.287))


def test_parser_requires_every_period_for_every_receptor(tmp_path: Path) -> None:
    complete = tmp_path / "complete.csv"
    complete.write_text(_rline_text(), encoding="utf-8")
    parsed = parse_rline(complete, expected_receptors=2, expected_periods=2)
    assert len(parsed) == 4

    truncated = tmp_path / "truncated.csv"
    truncated.write_text(_rline_text(include_last=False), encoding="utf-8")
    with pytest.raises(PipelineValidationError, match="cada receptor.*2 periodos"):
        parse_rline(truncated, expected_receptors=2, expected_periods=2)


def test_parser_validates_rline_column_names(tmp_path: Path) -> None:
    path = tmp_path / "bad_header.csv"
    path.write_text(_rline_text(valid_header=False), encoding="utf-8")

    with pytest.raises(PipelineValidationError, match="colunas RLINE inesperadas"):
        parse_rline(path, expected_receptors=2, expected_periods=2)


@pytest.mark.parametrize(("before", "after", "error"), [
    ("2 Receptors", "3 Receptors", "cabecalho declara"),
    ("1988,61,1,", "1988,367,1,", "Julian Day"),
    ("1988,61,2,", "1988,61,25,", "Hour"),
    ("1988,61,2,", "1988,61,1.5,", "inteiros"),
    ("1988,61,2,", "1988,61,1,", "duplicados"),
    ("0.0,3.0, ", "0.0,-99.0, ", "negativa"),
    ("0.0,3.0, ", "0.0,infinite, ", "numerico"),
    ("0.0,3.0, ", "0.0,inf, ", "finitos"),
    ("0.0,3.0, ", "0.0,, ", "ausentes"),
    ("0.0,3.0, ", "0.0,3.0,unexpected", "oitava coluna"),
    ("0.0,3.0, ", "1.5,3.0, ", "mais de um Z"),
])
def test_hourly_corruption_is_reported_before_averaging(tmp_path, before, after, error):
    output = tmp_path / "output.csv"
    output.write_text(_rline_text().replace(before, after))
    with pytest.raises(PipelineValidationError, match=error):
        parse_rline(output, expected_periods=2)


@pytest.mark.parametrize("content", [b"", b"RLINEv1_2\n", b"\xff", _rline_text().split("1988,")[0].encode()])
def test_truncated_or_unreadable_hourly_file_is_a_validation_error(tmp_path, content):
    output = tmp_path / "output.csv"
    output.write_bytes(content)
    with pytest.raises(PipelineValidationError):
        parse_rline(output)


def test_parser_rejects_wrong_receptor_height(tmp_path: Path) -> None:
    path = tmp_path / "wrong_z.csv"
    path.write_text(_rline_text(), encoding="utf-8")
    expected = pd.DataFrame({"X": [0.0, 1.0], "Y": [0.0, 0.0], "Z": [1.5, 1.5]})

    with pytest.raises(PipelineValidationError, match="correspondencia.*nao e bijetiva"):
        parse_rline(
            path,
            expected_receptors=2,
            expected_periods=2,
            expected_coordinates=expected,
            coordinate_tolerance=0.001,
        )


def test_tolerant_merge_is_bijective_without_rounding() -> None:
    aermod = pd.DataFrame({"X": [0.0, 1.0], "Y": [0.0, 0.0], "conc": [10.0, 20.0]})
    rline = pd.DataFrame({"X": [0.0005, 1.0005], "Y": [0.0, 0.0], "C": [5.0, 10.0]})

    with pytest.raises(PipelineValidationError, match="correspondencia exata"):
        merge_one_to_one(aermod, rline)

    merged = merge_one_to_one(aermod, rline, coordinate_tolerance=0.001)
    assert merged["X"].tolist() == [0.0, 1.0]
    assert merged["ratio"].tolist() == [2.0, 2.0]


def test_tolerant_merge_scales_to_large_coordinate_sets() -> None:
    size = 100_000
    coordinates = pd.Series(range(size), dtype="float64")
    aermod = pd.DataFrame(
        {"X": coordinates, "Y": 0.0, "conc": 2.0}
    )
    rline = pd.DataFrame(
        {"X": coordinates + 0.0005, "Y": 0.0, "C": 1.0}
    )

    merged = merge_one_to_one(aermod, rline, coordinate_tolerance=0.001)

    assert len(merged) == size
    assert merged["ratio"].eq(2.0).all()


def test_agreement_metrics_expose_high_error_hidden_by_correlation(
    case_paths: dict[str, Path],
) -> None:
    config = load_case_config(case_paths["caso1_referencia"] / "config.json")
    rline = pd.Series(10.0 ** (pd.Series(range(100), dtype=float) * 4.0 / 99.0))
    ratios = pd.Series([1.0] * 51 + [10.0] * 49)
    merged = pd.DataFrame(
        {
            "X": pd.Series(range(100), dtype=float),
            "Y": 0.0,
            "C": rline,
            "conc": rline * ratios,
        }
    )

    metrics = calculate_metrics(merged, config)

    assert metrics["r2_global"] is not None and metrics["r2_global"] > 0.95
    assert metrics["ratio_mediana"] == pytest.approx(1.0)
    assert metrics["fac2"] == pytest.approx(0.51)
    assert metrics["p95_abs_log10_error"] == pytest.approx(1.0)


def test_zero_concentrations_are_structurally_valid_but_reported(
    case_paths: dict[str, Path],
) -> None:
    config = load_case_config(case_paths["caso1_referencia"] / "config.json")
    merged = pd.DataFrame(
        {
            "X": [0.0, 1.0, 2.0, 3.0],
            "Y": [0.0, 0.0, 0.0, 0.0],
            "conc": [0.0, 1.0, 2.0, 0.0],
            "C": [0.0, 1.0, 1.0, 1.0],
        }
    )

    metrics = calculate_metrics(merged, config)

    assert metrics["zero_agreement_count"] == 1
    assert metrics["zero_mismatch_count"] == 1
    assert metrics["positive_pair_count"] == 2
    assert metrics["correlacao_log"] is None


def test_concentration_pivot_is_independent_of_row_order() -> None:
    shuffled = pd.DataFrame(
        {
            "X": [1.0, 0.0, 1.0, 0.0],
            "Y": [1.0, 0.0, 0.0, 1.0],
            "conc": [11.0, 0.0, 1.0, 10.0],
        }
    )

    pivot = concentration_pivot(shuffled)

    assert pivot.index.tolist() == [0.0, 1.0]
    assert pivot.columns.tolist() == [0.0, 1.0]
    assert pivot.to_numpy().tolist() == [[0.0, 1.0], [10.0, 11.0]]


def _standalone_inputs(tmp_path: Path, *, month: int = 3) -> tuple[Path, Path]:
    receptors = tmp_path / "Receptor_Road.txt"
    receptors.write_text(
        "receptors\nX Y Z\n---\n0.0 0.0 0.0\n1.0 0.0 0.0\n",
        encoding="utf-8",
    )
    meteorology = tmp_path / "ONSITE.SFC"
    meteorology.write_text(
        f"VERSION: 26135\n1988 {month} 1 61 1 met fields\n1988 {month} 1 61 2 met fields\n",
        encoding="utf-8",
    )
    return receptors, meteorology


@pytest.mark.parametrize("change", ["none", "missing", "truncated", "duplicate", "count", "mean", "group"])
def test_daily_means_reconcile_all_groups(tmp_path: Path, change: str) -> None:
    output = tmp_path / "out.csv"
    daily = tmp_path / "out_DailyAve.csv"
    receptors, met = _standalone_inputs(tmp_path)
    header = _rline_text().splitlines()[11].replace("C_HWY,", "C_HWY, C_OTHER,")
    hourly_rows = ["1988,61,1,0,0,0,0,3,", "1988,61,1,1,0,0,2,3,",
                   "1988,61,2,0,0,0,2,5,", "1988,61,2,1,0,0,4,5,"]
    output.write_text("\n".join([header, *hourly_rows]))
    daily_header = header.replace("Hour,", "# Hours,")
    rows = ["1988,61,2,0,0,0,1,4,", "1988,61,2,1,0,0,3,4,"]
    if change == "duplicate":
        rows.append(rows[0])
    elif change == "truncated":
        rows.pop()
    elif change == "count":
        rows[1] = rows[1].replace(",61,2,", ",61,1,")
    elif change == "mean":
        rows[1] = rows[1].replace(",3,4,", ",3,5,")
    elif change == "group":
        daily_header = daily_header.replace("C_OTHER", "C_UNKNOWN")
    if change != "missing":
        daily.write_text("\n".join([daily_header, *rows]))
    if change == "none":
        validate_rline_output(output, receptors, met, daily_output=daily)
    else:
        with pytest.raises(PipelineValidationError, match="diari|DailyAve"):
            validate_rline_output(output, receptors, met, daily_output=daily)


def test_standalone_validation_rejects_invalid_calendar(tmp_path: Path) -> None:
    output = tmp_path / "output.csv"
    output.write_text(_rline_text(), encoding="utf-8")
    receptors, meteorology = _standalone_inputs(tmp_path, month=13)

    with pytest.raises(PipelineValidationError, match="periodo meteorologico invalido"):
        validate_rline_output(output, receptors, meteorology)


def test_standalone_validation_rejects_missing_value_sentinel(tmp_path: Path) -> None:
    output = tmp_path / "output.csv"
    output.write_text(
        _rline_text().replace("1988,61,1,0.0,0.0,0.0,1.0", "1988,61,1,0.0,0.0,0.0,-99.0"),
        encoding="utf-8",
    )
    receptors, meteorology = _standalone_inputs(tmp_path)

    with pytest.raises(PipelineValidationError, match="sentinela"):
        validate_rline_output(output, receptors, meteorology)


def _aermod_plot_text() -> str:
    return "\n".join(
            [
                "* AERMOD",
                "* AERMET",
                "* MODELING OPTIONS USED",
                "* PLOT FILE OF PERIOD VALUES",
                "* FOR A TOTAL OF 1 RECEPTORS.",
                "* FORMAT",
                "* X Y AVERAGE CONC ZELEV ZHILL ZFLAG AVE GRP NUM HRS NET ID",
                "* ____________",
                "0.0 0.0 1.0 0.0 0.0 0.0 PERIOD ALL 00000001 RCART",
            ]
        ) + "\n"


@pytest.mark.parametrize(("before", "after", "error"), [
    ("TOTAL OF 1", "TOTAL OF 999", "declara 999 receptores"),
    ("FOR A TOTAL OF", "FOR", "total declarado"),
    ("NUM HRS", "other", "cabecalho de colunas"),
    ("1.0 0.0", "-1.0 0.0", "negativa"),
    ("PERIOD ALL", "DAILY ALL", "AVE deve ser PERIOD"),
    ("PERIOD ALL", "PERIOD OTHER", "GRP"),
    (" RCART", " OTHER", "NETID"),
    ("00000001", "00000002", "NHRS"),
    (" RCART", "", "colunas AERMOD"),
])
def test_aermod_rejects_wrong_period_group_grid_or_measurement(tmp_path, before, after, error):
    output = tmp_path / "CONC_PLOT.PLT"
    output.write_text(_aermod_plot_text().replace(before, after))
    with pytest.raises(PipelineValidationError, match=error):
        parse_aermod(output, expected_group="ALL", expected_netid="RCART", expected_periods=1)


@pytest.mark.parametrize(("line", "error"), [
    ("1988 3 1", "incompleto"), ("1988 3 1 60 1", "inconsistentes"),
    ("1988 3 1 61 1\n1988 3 1 61 1", "duplicado"), ("\n", "nenhum periodo"),
])
def test_bad_surface_periods_are_rejected(tmp_path, line, error):
    from rline_pipeline.parsing import parse_rline_meteorology_periods
    surface = tmp_path / "ONSITE.SFC"
    surface.write_text("VERSION: 26135\n" + line + "\n")
    with pytest.raises(PipelineValidationError, match=error):
        parse_rline_meteorology_periods(surface)


@pytest.mark.parametrize(("row", "error"), [
    ("0 0", "incompleto"), ("0 bad 0", "nao numerico"), ("nan 0 0", "nao finito"),
    ("", "nenhum receptor"), ("0 0 0\n0 0 0", "duplicadas"),
])
def test_invalid_receptors_cannot_validate_daily_results(tmp_path, row, error):
    output = tmp_path / "out.csv"
    output.write_text(_rline_text())
    receptors, met = _standalone_inputs(tmp_path)
    receptors.write_text("receptores\nXYZ\n---\n" + row + "\n")
    with pytest.raises(PipelineValidationError, match=error):
        validate_rline_output(output, receptors, met)


def test_aermod_completion_rejects_missing_hours(tmp_path: Path) -> None:
    report = tmp_path / "AERMOD.out"
    report.write_text(
        "A Total of 0 Fatal Error Message(s)\n"
        "A Total of 2 Hours Were Processed\n"
        "A Total of 1 Missing Hours Identified\n"
        "AERMOD Finishes Successfully\n",
        encoding="utf-8",
    )

    with pytest.raises(PipelineValidationError, match="missing.*zero"):
        validate_aermod_completion(report, 2)
