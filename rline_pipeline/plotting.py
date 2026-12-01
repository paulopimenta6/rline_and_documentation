"""Graficos e pos-processamento validados dos casos."""

from __future__ import annotations

import math
import json
from pathlib import Path
import os
import re
import tempfile
from typing import Iterable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ._io import atomic_write_text, publish_file_set
from .analysis import DEFAULT_COORDINATE_TOLERANCE, calculate_metrics, load_case_results
from .config import CaseConfig
from .errors import PipelineValidationError
from .provenance import RUN_MANIFEST, case_variant, sha256_file, verify_run_manifest


def concentration_pivot(frame: pd.DataFrame, value_column: str = "conc") -> pd.DataFrame:
    """Organiza concentracoes por Y/X, sem depender da ordem das linhas."""

    missing = sorted({"X", "Y", value_column} - set(frame.columns))
    if missing:
        raise PipelineValidationError(f"dados sem colunas para pivot: {missing}")
    try:
        pivot = frame.pivot(index="Y", columns="X", values=value_column)
    except ValueError as error:
        raise PipelineValidationError(f"nao foi possivel criar pivot X/Y: {error}") from error
    pivot = pivot.sort_index(axis=0).sort_index(axis=1)
    if pivot.empty or pivot.isna().any().any():
        missing_cells = int(pivot.isna().sum().sum())
        raise PipelineValidationError(
            f"grade X/Y incompleta para grafico: {missing_cells} celulas ausentes"
        )
    values = pivot.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise PipelineValidationError("grade de concentracao contem valor nao finito")
    return pivot


def select_transect(
    merged: pd.DataFrame, config: CaseConfig, requested_x: float | None = None
) -> tuple[float, pd.DataFrame]:
    """Seleciona o X de grade mais proximo de um transecto valido da rodovia."""

    target = config.transecto_x if requested_x is None else requested_x
    if not np.isfinite(target):
        raise PipelineValidationError("coordenada do transecto deve ser finita")
    grid_start = config.grid.xini
    grid_end = config.grid.xmax
    valid_start = max(0.0, grid_start)
    valid_end = min(config.comprimento, grid_end)
    if not valid_start <= target <= valid_end:
        raise PipelineValidationError(
            f"transecto {target:g} fora da intersecao rodovia/grade "
            f"[{valid_start:g}, {valid_end:g}]"
        )
    available = np.sort(merged["X"].unique().astype(float))
    available = available[
        (available >= valid_start - DEFAULT_COORDINATE_TOLERANCE)
        & (available <= valid_end + DEFAULT_COORDINATE_TOLERANCE)
    ]
    if available.size == 0:
        raise PipelineValidationError("nenhuma coordenada X disponivel para transecto")
    selected = float(available[np.argmin(np.abs(available - target))])
    transect = merged.loc[merged["X"].eq(selected)].sort_values("Y", kind="stable")
    if len(transect) != config.grid.yn:
        raise PipelineValidationError(
            f"transecto X={selected:g} incompleto: {len(transect)}/{config.grid.yn} receptores"
        )
    return selected, transect


def _contour_levels(values: np.ndarray) -> np.ndarray:
    upper = float(np.max(values))
    if not np.isfinite(upper) or upper < 0:
        raise PipelineValidationError("concentracoes invalidas para mapa de contorno")
    return np.linspace(0.0, upper or 1.0, 40)


def metric_text(value: float | int | None, digits: int = 3) -> str:
    return "indisponível" if value is None else f"{value:.{digits}f}"


def receptor_table(merged: pd.DataFrame, config: CaseConfig) -> pd.DataFrame:
    table = merged[["X", "Y", "conc", "C", "ratio"]].rename(columns={
        "X": "x_m", "Y": "y_m", "conc": "aermod_ug_m3", "C": "rline_ug_m3",
        "ratio": "razao_aermod_rline",
    }).sort_values(["y_m", "x_m"])
    dx = table.x_m - table.x_m.clip(0, config.comprimento)
    dy = table.y_m - config.y_rodovia
    table["distancia_ao_segmento_m"] = np.hypot(dx, dy)
    table["sobre_pista"] = (dx == 0) & (dy.abs() <= config.width / 2)
    table["periodo_horas"] = config.periodos_esperados
    table["diferenca_aermod_menos_rline_ug_m3"] = table.aermod_ug_m3 - table.rline_ug_m3
    return table


def _mark_road(axis, xs: np.ndarray, ys: np.ndarray, config: CaseConfig) -> None:
    on_road = (xs >= 0) & (xs <= config.comprimento) & (abs(ys-config.y_rodovia) <= config.width/2)
    axis.scatter(xs[on_road], ys[on_road], facecolors="none", edgecolors="white",
                 s=12, linewidths=0.6, label="Receptor sobre a pista", zorder=4)


def _save_figure(figure: plt.Figure, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.stem}.plot.",
        suffix=destination.suffix,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        figure.savefig(temporary, dpi=150)
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def render_concentration_plot(
    aermod: pd.DataFrame,
    merged: pd.DataFrame,
    config: CaseConfig,
    output_path: str | Path,
    *,
    transect_x: float | None = None,
) -> Path:
    """Gera mapa AERMOD e perfil transversal AERMOD/RLINE."""

    pivot = concentration_pivot(aermod, "conc")
    selected_x, transect = select_transect(merged, config, transect_x)
    xs = pivot.columns.to_numpy(dtype=float)
    ys = pivot.index.to_numpy(dtype=float)
    values = pivot.to_numpy(dtype=float)
    mesh_x, mesh_y = np.meshgrid(xs, ys)

    figure, axes = plt.subplots(1, 2, figsize=(14, 5.5))
    contour = axes[0].contourf(
        mesh_x,
        mesh_y,
        values,
        levels=_contour_levels(values),
        cmap="inferno",
    )
    colorbar = figure.colorbar(contour, ax=axes[0])
    colorbar.set_label("Conc. PERIOD (ug/m3)")
    if not values.any():
        colorbar.set_ticks([0])
    _mark_road(axes[0], mesh_x, mesh_y, config)
    axes[0].plot(
        [0.0, config.comprimento],
        [config.y_rodovia, config.y_rodovia],
        color="cyan",
        linewidth=3,
        label="Rodovia",
    )
    axes[0].axvline(
        selected_x,
        color="white",
        linestyle="--",
        linewidth=1,
        label=f"Transecto X={selected_x:g} m",
    )
    axes[0].set_title(f"{config.nome} - concentracao PERIOD AERMOD")
    axes[0].set_xlabel("X (m)")
    axes[0].set_ylabel("Y (m)")
    axes[0].set_aspect("equal")
    axes[0].grid(alpha=0.25)
    axes[0].legend(loc="upper right")

    axes[1].plot(
        transect["Y"],
        transect["conc"],
        "o-",
        markersize=3,
        linewidth=1.5,
        color="firebrick",
        label="AERMOD (PERIOD)",
    )
    axes[1].plot(
        transect["Y"],
        transect["C"],
        "s-",
        markersize=3,
        linewidth=1.2,
        color="royalblue",
        label=f"RLINE (media {config.periodos_esperados} h)",
    )
    axes[1].axvline(
        config.y_rodovia,
        color="black",
        linestyle="--",
        linewidth=0.8,
        label=f"Eixo da rodovia Y={config.y_rodovia:g} m",
    )
    axes[1].set_xlabel("Y transversal (m)")
    axes[1].set_ylabel("Concentracao (ug/m3)")
    axes[1].set_title(f"Transecto perpendicular em X={selected_x:g} m")
    axes[1].grid(alpha=0.3)
    axes[1].legend()

    destination = Path(output_path)
    figure.tight_layout()
    try:
        _save_figure(figure, destination)
    finally:
        plt.close(figure)
    return destination


def render_comparison_plot(
    merged: pd.DataFrame,
    config: CaseConfig,
    output_path: str | Path,
    *,
    transect_x: float | None = None,
) -> Path:
    """Gera transecto, scatter log-log e razao AERMOD/RLINE."""

    metrics = calculate_metrics(merged, config)
    selected_x, transect = select_transect(merged, config, transect_x)
    ordered = merged.sort_values(["Y", "X"], kind="stable")

    figure, axes = plt.subplots(1, 3, figsize=(15, 4.6))
    axes[0].plot(transect["Y"], transect["conc"], "-o", markersize=3, label="AERMOD (PERIOD)")
    axes[0].plot(
        transect["Y"],
        transect["C"],
        "-s",
        markersize=3,
        label=f"RLINE (media {config.periodos_esperados} h)",
    )
    axes[0].axvline(config.y_rodovia, color="black", linestyle="--", linewidth=0.8)
    axes[0].set_xlabel(f"Y transversal (m), X={selected_x:g} m")
    axes[0].set_ylabel("Concentracao (ug/m3)")
    axes[0].set_title(f"Transecto em X={selected_x:g} m")
    axes[0].legend()
    axes[0].grid(alpha=0.3)

    positive = ordered.loc[(ordered.C > 0) & (ordered.conc > 0), ["C", "conc"]]
    if positive.empty:
        axes[1].text(0.5, 0.5, "Sem pares positivos", ha="center", transform=axes[1].transAxes)
    else:
        axes[1].loglog(positive.C, positive.conc, ".", markersize=4, alpha=0.6)
        limits = [positive.min().min(), positive.max().max()]
        axes[1].plot(limits, limits, "k--", linewidth=0.8, label="1:1")
        axes[1].legend()
    axes[1].set_xlabel("RLINE standalone (ug/m3)")
    axes[1].set_ylabel("AERMOD RLINE (ug/m3)")
    axes[1].set_title(
        f"Log-log ({len(positive)}/{len(ordered)} pares positivos)\n"
        f"R² global={metric_text(metrics['r2_global'])}, "
        f"trecho={metric_text(metrics['r2_trecho'])}"
    )
    axes[1].grid(alpha=0.3, which="both")

    axes[2].plot(transect["Y"], transect["ratio"], "-o", markersize=4, label=f"X={selected_x:g} m")
    axes[2].axhline(1.0, color="black", linestyle="--", linewidth=0.8)
    axes[2].set_xlabel("Y transversal (m)")
    axes[2].set_ylabel("Razao AERMOD / RLINE")
    axes[2].set_title("Razao de concentracoes")
    axes[2].legend()
    axes[2].grid(alpha=0.3)

    figure.suptitle(f"Comparacao AERMOD vs RLINE standalone - {config.nome}", fontsize=11)
    destination = Path(output_path)
    figure.tight_layout()
    try:
        _save_figure(figure, destination)
    finally:
        plt.close(figure)
    return destination


def write_case_summary(
    output_path: str | Path,
    config: CaseConfig,
    metrics: dict[str, float | int | None],
    *,
    details: str = "",
) -> Path:
    """Grava as metricas calculadas sobre o conjunto integral validado."""

    content = "".join(
        [
            f"Caso: {config.nome}\n",
            f"Receptores comparados: {int(metrics['n'])}\n",
            "AERMOD PERIOD max: "
            f"{metrics['max_aermod']:.1f} | RLINE media max: {metrics['max_rline']:.1f}\n",
            "Media AERMOD: "
            f"{metrics['media_aermod']:.1f} | Media RLINE: {metrics['media_rline']:.1f}\n",
            "Ratio AERMOD/RLINE: "
            f"media {metric_text(metrics['ratio_media'])} mediana {metric_text(metrics['ratio_mediana'])}\n",
            f"Correlacao(log-log) global : {metric_text(metrics['correlacao_log'], 4)}\n",
            f"R2(log-log) global : {metric_text(metrics['r2_global'], 4)}\n",
            "R2(log-log) trecho "
            f"(0..{config.comprimento:g} m): {metric_text(metrics['r2_trecho'], 4)}  "
            f"[n={int(metrics['n_trecho'])}]\n",
            f"FAC2 entre pares positivos: {metric_text(metrics['fac2'])}\n",
            f"Pares excluídos da escala log: {metrics['n'] - metrics['positive_pair_count']}\n",
            details,
        ]
    )
    destination = Path(output_path)
    return atomic_write_text(destination, content)


def write_case_tables(
    directory: Path,
    output: Path,
    config: CaseConfig,
    merged: pd.DataFrame,
    metrics: dict[str, float | int | None],
    variant: str,
) -> None:
    table = receptor_table(merged, config)
    table.to_csv(output / "receptores.csv", index=False)
    lines = [f"RLINE: {variant}", f"Média de {config.periodos_esperados} h (µg/m³)"]
    for model in ["aermod", "rline"]:
        peak = table.loc[table[f"{model}_ug_m3"].idxmax()]
        lines.append(f"Pico {model.upper()} em X={peak.x_m:g} m, Y={peak.y_m:g} m")
    report = (directory / "rodada_aermod/RLINE_TEST.out").read_text(errors="replace")
    warnings = dict.fromkeys(
        line.strip() for line in report.splitlines() if re.match(r"^\s*\w+ W\d{3}\s", line)
    )
    lines.extend(["Avisos AERMOD", *warnings])
    diagnostics = directory / "rodada_rline/avisos.txt"
    lines.append("Avisos RLINE")
    lines.append(
        diagnostics.read_text(encoding="utf-8").strip()
        if diagnostics.is_file()
        else "Registro de avisos indisponível para esta rodada."
    )
    lines.append("A proximidade fonte-receptor pode limitar a convergência no RLINE.")
    write_case_summary(output / "resumo.txt", config, metrics, details="\n".join(lines) + "\n")


def process_case(
    case_dir: str | Path,
    *,
    transect_x: float | None = None,
    output_dir: str | Path | None = None,
    summary_path: str | Path | None = None,
    variant: str | None = None,
) -> tuple[dict[str, float | int], tuple[Path, Path, Path]]:
    """Valida o caso inteiro e somente entao gera graficos e resumo."""

    directory = Path(case_dir)
    config, aermod, _rline, _period, merged = load_case_results(directory)
    metrics = calculate_metrics(merged, config)
    graphics = Path(output_dir) if output_dir is not None else directory / "graficos"
    summary = Path(summary_path) if summary_path is not None else directory / "resumo.txt"
    concentration_path = graphics / "conc_periodo_rline.png"
    comparison_path = graphics / "conc_aermod_vs_rline.png"
    with tempfile.TemporaryDirectory(prefix="rline-postprocess-") as temporary:
        staging = Path(temporary)
        staged_concentration = render_concentration_plot(
            aermod,
            merged,
            config,
            staging / "conc_periodo_rline.png",
            transect_x=transect_x,
        )
        staged_comparison = render_comparison_plot(
            merged,
            config,
            staging / "conc_aermod_vs_rline.png",
            transect_x=transect_x,
        )
        seal = verify_run_manifest(directory) if (directory / RUN_MANIFEST).is_file() else None
        if variant is None:
            variant = seal["rline_variant"] if seal else case_variant(directory)
        write_case_tables(directory, staging, config, merged, metrics, variant)
        outputs = [
            (staged_concentration, concentration_path),
            (staged_comparison, comparison_path),
            (staging / "resumo.txt", summary),
            (staging / "receptores.csv", summary.parent / "receptores.csv"),
        ]
        if seal:
            before = seal["files"].copy()
            for source, target in outputs:
                if target.resolve().is_relative_to(directory.resolve()):
                    name = target.resolve().relative_to(directory.resolve()).as_posix()
                    if name in seal["files"]:
                        seal["files"][name] = sha256_file(source)
            if before != seal["files"]:
                (staging / RUN_MANIFEST).write_text(
                    json.dumps(seal, indent=2) + "\n", encoding="utf-8"
                )
                outputs.append((staging / RUN_MANIFEST, directory / RUN_MANIFEST))
        publish_file_set(outputs)
    return metrics, (concentration_path, comparison_path, summary)


def plot_cases_summary(
    case_dirs: Iterable[str | Path], output_path: str | Path
) -> list[dict[str, object]]:
    """Gera comparativo somente se todos os casos configurados estiverem completos."""

    records: list[dict[str, object]] = []
    for case_dir in case_dirs:
        config, aermod, _rline, _period, merged = load_case_results(case_dir)
        records.append(
            {
                "config": config,
                "aermod": aermod,
                "metrics": calculate_metrics(merged, config),
            }
        )
    if not records:
        raise PipelineValidationError("nenhum caso configurado para o comparativo")

    column_count = min(2, len(records))
    map_rows = math.ceil(len(records) / column_count)
    figure = plt.figure(figsize=(13, 3.8 * map_rows + 3.2))
    grid_spec = figure.add_gridspec(
        map_rows + 1,
        column_count,
        height_ratios=[3] * map_rows + [2],
    )

    maxima = np.array([r["metrics"]["max_aermod"] for r in records])
    levels = _contour_levels(maxima)
    for index, record in enumerate(records):
        config = record["config"]
        aermod = record["aermod"]
        metrics = record["metrics"]
        assert isinstance(config, CaseConfig)
        assert isinstance(aermod, pd.DataFrame)
        assert isinstance(metrics, dict)
        axis = figure.add_subplot(grid_spec[index // column_count, index % column_count])
        pivot = concentration_pivot(aermod, "conc")
        xs = pivot.columns.to_numpy(dtype=float)
        ys = pivot.index.to_numpy(dtype=float)
        mesh_x, mesh_y = np.meshgrid(xs, ys)
        values = pivot.to_numpy(dtype=float)
        contour = axis.contourf(
            mesh_x,
            mesh_y,
            values,
            levels=levels,
            cmap="inferno",
        )
        axis.plot(
            [0.0, config.comprimento],
            [config.y_rodovia, config.y_rodovia],
            color="cyan",
            linewidth=3,
        )
        colorbar = figure.colorbar(contour, ax=axis, label="µg/m³")
        if not maxima.any():
            colorbar.set_ticks([0])
        _mark_road(axis, mesh_x, mesh_y, config)
        axis.set_title(f"{config.nome}\nR2(trecho)={metric_text(metrics['r2_trecho'])}", fontsize=9)
        axis.set_xlabel("X (m)")
        axis.set_ylabel("Y (m)")
        axis.set_aspect("equal")
        axis.tick_params(labelsize=7)

    bar_axis = figure.add_subplot(grid_spec[map_rows, :])
    names = [record["config"].nome for record in records]  # type: ignore[union-attr]
    positions = np.arange(len(names))
    width = 0.38
    aermod_max = [float(record["metrics"]["max_aermod"]) for record in records]  # type: ignore[index]
    rline_max = [float(record["metrics"]["max_rline"]) for record in records]  # type: ignore[index]
    bar_axis.bar(
        positions - width / 2,
        aermod_max,
        width,
        label="AERMOD RLINE (PERIOD)",
        color="#d1495b",
    )
    bar_axis.bar(
        positions + width / 2,
        rline_max,
        width,
        label="RLINE standalone (media)",
        color="#247ba0",
    )
    if min(*aermod_max, *rline_max) > 0:
        bar_axis.set_yscale("log")
    bar_axis.set_xticks(positions, names, rotation=15, ha="right", fontsize=8)
    bar_axis.set_ylabel("Concentracao maxima (µg/m³)")
    bar_axis.set_title("Concentracao maxima por caso")
    bar_axis.legend(fontsize=8)
    bar_axis.grid(alpha=0.3, axis="y")

    figure.suptitle("Resultados AERMOD/RLINE por caso configurado", fontsize=12)
    destination = Path(output_path)
    figure.tight_layout()
    try:
        _save_figure(figure, destination)
    finally:
        plt.close(figure)
    return records
