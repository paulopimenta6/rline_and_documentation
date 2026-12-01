"""Pair the three archived RLINE field experiments with their observations."""

from pathlib import Path
import json
import tempfile

import numpy as np
import pandas as pd

from ._io import publish_file_set
from .errors import PipelineValidationError
from .provenance import sha256_file


XYZ = ["X-Coordinate", "Y-Coordinate", "Z-Coordinate"]
MODEL_KEYS = ["Year", "Julian_Day", "Hour"]


def _check_nonnegative(values: pd.DataFrame, source: str) -> None:
    numbers = values.to_numpy(dtype=float)
    if np.isinf(numbers).any() or (numbers < 0).any():
        raise PipelineValidationError(f"{source}: valor negativo ou infinito")


def _load_model(directory: Path, output: str, met: str, receptors: str):
    frame = pd.read_csv(directory / output, skiprows=11, skipinitialspace=True)
    frame.columns = frame.columns.str.strip()
    _check_nonnegative(frame.filter(regex=r"^C_"), output)
    periods = pd.read_csv(
        directory / met,
        sep=r"\s+",
        skiprows=1,
        header=None,
        usecols=range(5),
        names=["Year", "month", "day", "Julian_Day", "Hour"],
    )
    locations = pd.read_csv(directory / receptors, sep=r"\s+", skiprows=3, names=XYZ)
    # Each SFC row produces one block of receptors. Real clock hours can repeat.
    times = periods.loc[periods.index.repeat(len(locations))].reset_index(drop=True)
    coords = np.tile(locations[XYZ].to_numpy(), (len(periods), 1))
    if (
        not np.array_equal(frame[MODEL_KEYS], times[MODEL_KEYS])
        or not np.array_equal(frame[XYZ], coords)
        or locations.duplicated().any()
    ):
        raise PipelineValidationError(f"{output}: ordem, períodos ou coordenadas divergentes")
    frame["periodo"] = np.repeat(np.arange(1, len(periods) + 1), len(locations))
    frame["receptor"] = np.tile(np.arange(1, len(locations) + 1), len(periods))
    return frame, periods, locations


def _caltrans(directory: Path):
    frame, periods, locations = _load_model(
        directory, "CALTRANS99_Output.csv", "CALTRANS99_met.sfc", "CALTRANS99_ALLreceptors.txt"
    )
    obs = pd.read_excel(directory / "CALTRANS99_data.xlsx", sheet_name="Sheet1", header=7)
    _check_nonnegative(obs.filter(regex=r"^(LOC|NB|SB)"), "CALTRANS99_data.xlsx")
    stations = ["LOC1", "LOC2", "LOC3/4", "LOC5/6", "LOC7", "LOC8", "canteiro"]
    distances = np.array([-200, -100, -50, 50, 100, 200, 0])
    measured_distances = np.sign(locations[XYZ[0]]) * np.hypot(locations[XYZ[0]], locations[XYZ[1]])
    if len(obs) != len(periods) or not np.allclose(distances, measured_distances, atol=0.02):
        raise PipelineValidationError("CALTRANS: inventário de intervalos ou distâncias divergente")
    start = pd.to_datetime(obs.Date.dt.strftime("%Y-%m-%d") + " " + obs["Start time"].astype(str))
    end = pd.to_datetime(obs.Date.dt.strftime("%Y-%m-%d") + " " + obs["End time"].astype(str))
    if not (end - start).eq(pd.Timedelta(minutes=30)).all():
        raise PipelineValidationError("CALTRANS: duração diferente de 30 minutos")
    # Hour in the SFC is a sequential slot, not the wall-clock half-hour.
    for _, block in periods.groupby(["Year", "Julian_Day"], sort=False):
        clock = start.iloc[block.index] - start.iloc[block.index].dt.normalize()
        if not clock.diff().iloc[1:].eq(pd.Timedelta(minutes=30)).all():
            raise PipelineValidationError("CALTRANS: intervalos fora da sequência de medição")
    obs["canteiro"] = obs[["LOC9", "LOC10", "LOC11", "LOC12"]].mean(axis=1, skipna=False)
    n = len(locations)
    frame["estacao"] = np.tile(stations, len(obs))
    frame["data_met"] = np.repeat(
        pd.to_datetime(
            dict(year=1900 + periods.Year, month=periods.month, day=periods.day)
        ).dt.strftime("%Y-%m-%d"),
        n,
    ).to_numpy()
    frame["inicio_observado"] = np.repeat(start.astype(str), n).to_numpy()
    frame["fim_observado"] = np.repeat(end.astype(str), n).to_numpy()
    frame["data_compativel"] = frame.data_met == frame.inicio_observado.str[:10]
    frame["emissao_nb_ml_km_s"] = np.repeat(obs["NB (ml/km-s)"], n).to_numpy()
    frame["emissao_sb_ml_km_s"] = np.repeat(obs["SB (ml/km-s)"], n).to_numpy()
    frame["modelado"] = (
        frame.C_NB * frame.emissao_nb_ml_km_s + frame.C_SB * frame.emissao_sb_ml_km_s
    ) / 1000
    frame["observado"] = obs[stations].to_numpy().ravel()
    return frame, "SF6", "ppt", "(C_NB * NB + C_SB * SB) / 1000"


def _idaho(directory: Path):
    frame, _, _ = _load_model(
        directory,
        "IF2009_Output_INF_Case1235.csv",
        "IF2009_Case1235.sfc",
        "IF2009_Receptors_INF.txt",
    )
    obs = pd.read_csv(directory / "IdahoFalls_crosswindintegrated_data.csv", skiprows=2).rename(
        columns={"Test": "Julian_Day", "Bag": "Hour", "x (m)": XYZ[0], "C (ppb)": "observado"}
    )
    frame = frame.merge(
        obs, on=["Julian_Day", "Hour", XYZ[0]], how="outer", validate="one_to_one", indicator=True
    )
    if not frame.pop("_merge").eq("both").all():
        raise PipelineValidationError("Idaho Falls: chave teste, bolsa ou distância sem par")
    frame["emissao_g_s"] = frame.Julian_Day.map({1: 0.05, 2: 0.04, 3: 0.03, 5: 0.03})
    if frame.emissao_g_s.isna().any():
        raise PipelineValidationError("Idaho Falls: teste sem taxa de emissão documentada")
    frame["modelado"] = frame.C_IF * frame.emissao_g_s / 54 / 5.34
    return frame, "SF6", "ppb", "C_IF * emissao_g_s / 54 / 5.34"


def _raleigh(directory: Path):
    frame, periods, locations = _load_model(
        directory, "Ral2006_Output.csv", "Ral_2006_NO.sfc", "Ral2006_Receptors.txt"
    )
    obs = pd.read_excel(directory / "Raleigh_NOdata.xlsx", sheet_name="Sheet1")
    if not np.array_equal(
        obs[["month", "day", "hour"]], periods[["month", "day", "Hour"]]
    ) or not np.array_equal(locations[XYZ], [[9.01, 21.16, 2], [12.93, 30.36, 2]]):
        raise PipelineValidationError("Raleigh: período ou ordem dos dois receptores divergente")
    frame["estacao"] = np.tile(["ORS1", "ORS2"], len(obs))
    frame["data_met"] = np.repeat(
        pd.to_datetime(
            dict(year=2000 + periods.Year, month=periods.month, day=periods.day)
        ).dt.strftime("%Y-%m-%d"),
        2,
    ).to_numpy()
    frame["intervalo_na_hora"] = np.repeat(
        obs.groupby(["month", "day", "hour"]).cumcount() + 1, 2
    ).to_numpy()
    frame["trafego_veiculo_milha"] = np.repeat(obs["traffic (veh.*mi.)"], 2).to_numpy()
    frame["observado"] = obs[["ORS1 (ppb)", "ORS2 (ppb)"]].to_numpy().ravel()
    frame["modelado"] = (
        frame.C_RFS * frame.trafego_veiculo_milha * 0.5 * 1.6 / (8 * 1000 * 600 * 1.34)
    )
    return frame, "NO", "ppb", "C_RFS * trafego_veiculo_milha * 0.5 * 1.6 / (8 * 1000 * 600 * 1.34)"


def export_field_comparisons(data_root: Path, output: Path) -> dict:
    experiments = {
        "caltrans": ("CALTRANS_RLINE", _caltrans),
        "idaho-falls": ("IdahoFalls_RLINE", _idaho),
        "raleigh": ("Raleigh_RLINE", _raleigh),
    }
    report = {
        "schema_version": 1,
        "evidence_class": "field_validation",
        "gate": False,
        "model": "RLINE v1.2, saídas históricas distribuídas",
        "experiments": {},
    }
    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary)
        for name, (folder, reader) in experiments.items():
            directory = data_root / folder
            frame, gas, unit, formula = reader(directory)
            frame = frame.drop(
                columns=[c for c in frame if c.startswith("Unnamed:") and frame[c].isna().all()]
            )
            values = frame[["observado", "modelado"]]
            _check_nonnegative(values, name)
            date_ok = frame.get("data_compativel", pd.Series(True, index=frame.index))
            frame["unidade"] = unit
            frame["incluido"] = values.notna().all(axis=1) & date_ok
            pairs = frame.loc[frame.incluido, ["observado", "modelado"]]
            difference = pairs.modelado - pairs.observado
            report["experiments"][name] = {
                "species": gas,
                "unit": unit,
                "formula": formula,
                "rows": len(frame),
                "paired": len(pairs),
                "missing_observed": int(frame.observado.isna().sum()),
                "missing_modeled": int(frame.modelado.isna().sum()),
                "date_mismatch": int((~date_ok).sum()),
                "mean_bias": float(difference.mean()) if len(pairs) else None,
                "mean_absolute_error": float(difference.abs().mean()) if len(pairs) else None,
                "inputs_sha256": {
                    p.name: sha256_file(p)
                    for p in sorted(directory.iterdir())
                    if p.suffix.lower() in {".csv", ".xlsx", ".sfc", ".pdf", ".txt"}
                },
            }
            frame.to_csv(staging / f"{name}.csv", index=False)
        (staging / "campo.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        publish_file_set((p, output / p.name) for p in sorted(staging.iterdir()))
    return report
