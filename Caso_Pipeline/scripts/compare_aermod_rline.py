#!/usr/bin/env python3
"""Relatorio textual do caso historico usando o parser central validado."""

from __future__ import annotations

import argparse

from _pipeline_common import BASE, REFERENCE_CONFIG, load_reference
from rline_pipeline import calculate_metrics
from rline_pipeline.plotting import metric_text, select_transect, write_case_tables


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exportar", metavar="VARIANTE_RLINE")
    args = parser.parse_args()
    _config, _aermod, _rline, _period, merged = load_reference()
    metrics = calculate_metrics(merged, REFERENCE_CONFIG)
    selected_x, transect = select_transect(merged, REFERENCE_CONFIG)

    print(f"Receptores comparados: {int(metrics['n'])}")
    print(f"AERMOD max: {metrics['max_aermod']:.1f}  |  RLINE max: {metrics['max_rline']:.1f}")
    print(
        f"Media AERMOD: {metrics['media_aermod']:.1f}  |  Media RLINE: {metrics['media_rline']:.1f}"
    )
    print(
        f"Ratio AERMOD/RLINE: media {metric_text(metrics['ratio_media'])}  "
        f"mediana {metric_text(metrics['ratio_mediana'])}"
    )
    print(
        f"Correlacao log: {metric_text(metrics['correlacao_log'], 4)}  |  R2(log): {metric_text(metrics['r2_global'], 4)}"
    )
    print("\nTop 10 receptores por concentracao AERMOD:")
    print(merged.sort_values("conc", ascending=False).head(10).to_string(index=False))
    print(f"\nTransecto X={selected_x:g}:")
    print(transect[["Y", "conc", "C", "ratio"]].to_string(index=False))
    if args.exportar:
        write_case_tables(BASE, BASE, REFERENCE_CONFIG, merged, metrics, args.exportar)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
