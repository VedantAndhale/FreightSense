"""
scripts/build_benchmarks.py
───────────────────────────
One-time utility: reads DataCoSupplyChainDataset.csv and writes a compact
data/benchmarks.json that the FastAPI app loads at startup instead of the
raw ~50 MB CSV.

Run from the project root:
    uv run python scripts/build_benchmarks.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

CSV_PATH = Path("data/DataCoSupplyChainDataset.csv")
OUT_PATH = Path("data/benchmarks.json")

# Columns we need
COLS = [
    "Category Name",
    "Market",
    "Days for shipping (real)",
    "Days for shipment (scheduled)",
    "Order Item Profit Ratio",
    "Benefit per order",
    "Order Item Total",
    "Late_delivery_risk",
]


def build() -> None:
    if not CSV_PATH.exists():
        print(f"ERROR: {CSV_PATH} not found. Run from the project root.", file=sys.stderr)
        sys.exit(1)

    print(f"Loading {CSV_PATH} …", flush=True)
    df = pd.read_csv(CSV_PATH, usecols=COLS, encoding="utf-8", low_memory=False)

    print(f"  Rows loaded: {len(df):,}")

    # Derive actual delay (positive = late, negative = early)
    df["delay_days"] = df["Days for shipping (real)"] - df["Days for shipment (scheduled)"]

    group = df.groupby(["Category Name", "Market"])

    benchmarks: dict = {}
    for (category, market), gdf in group:
        key = f"{category}|||{market}"
        benchmarks[key] = {
            "category_name": category,
            "market": market,
            "sample_size": int(len(gdf)),
            "avg_scheduled_days": round(float(gdf["Days for shipment (scheduled)"].mean()), 3),
            "avg_actual_days": round(float(gdf["Days for shipping (real)"].mean()), 3),
            "avg_delay_days": round(float(gdf["delay_days"].mean()), 3),
            "late_delivery_rate": round(float(gdf["Late_delivery_risk"].mean()), 4),
            "avg_profit_ratio": round(float(gdf["Order Item Profit Ratio"].mean()), 4),
            "avg_benefit_per_order": round(float(gdf["Benefit per order"].mean()), 4),
            "avg_order_item_total": round(float(gdf["Order Item Total"].mean()), 4),
        }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(benchmarks, f, indent=2)

    print(f"  Benchmark groups written: {len(benchmarks):,}")
    print(f"  Output: {OUT_PATH}  ({OUT_PATH.stat().st_size / 1024:.1f} KB)")
    print("Done.")


if __name__ == "__main__":
    build()
