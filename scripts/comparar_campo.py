#!/usr/bin/env python3
"""Exporta os pares observados e modelados dos três experimentos de campo."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rline_pipeline.field import export_field_comparisons  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/reports/campo")
    args = parser.parse_args()
    report = export_field_comparisons(
        ROOT / "RLINE_v1_2.Evaluation_Data/Evaluation_data", args.output
    )
    for name, record in report["experiments"].items():
        print(f"{name}: {record['paired']}/{record['rows']} pares incluídos ({record['unit']})")
    print(args.output / "campo.json")


if __name__ == "__main__":
    main()
