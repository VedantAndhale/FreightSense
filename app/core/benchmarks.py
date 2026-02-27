from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional

from app.core.config import settings

# ---------------------------------------------------------------------------
# Module-level benchmark store — populated once at app startup via load().
# Key format: "Category Name|||Market"  (mirrors build_benchmarks.py)
# ---------------------------------------------------------------------------
_store: Dict[str, dict] = {}


def load() -> None:
    """Load benchmarks.json into the in-memory store.

    Called once from the FastAPI lifespan hook; safe to call again (idempotent).
    """
    global _store
    path = Path(settings.benchmarks_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Benchmarks file not found at '{path}'. "
            "Run 'uv run python scripts/build_benchmarks.py' first."
        )
    with open(path, encoding="utf-8") as f:
        _store = json.load(f)


def lookup(category_name: str, market: str) -> Optional[dict]:
    """Return the benchmark dict for the given category+market pair.

    Falls back to a category-only average if the exact market key is missing,
    and returns None if the category itself isn't found.
    """
    key = f"{category_name}|||{market}"
    if key in _store:
        return _store[key]

    # Partial fallback: average across all markets for this category
    matches = [v for k, v in _store.items() if k.startswith(f"{category_name}|||")]
    if not matches:
        return None

    # Compute a weighted average by sample_size
    total = sum(m["sample_size"] for m in matches)
    if total == 0:
        return matches[0]

    def wavg(field: str) -> float:
        return sum(m[field] * m["sample_size"] for m in matches) / total

    return {
        "category_name": category_name,
        "market": market,
        "sample_size": total,
        "avg_scheduled_days": wavg("avg_scheduled_days"),
        "avg_actual_days": wavg("avg_actual_days"),
        "avg_delay_days": wavg("avg_delay_days"),
        "late_delivery_rate": wavg("late_delivery_rate"),
        "avg_profit_ratio": wavg("avg_profit_ratio"),
        "avg_benefit_per_order": wavg("avg_benefit_per_order"),
        "avg_order_item_total": wavg("avg_order_item_total"),
    }


def all_categories() -> list[str]:
    """Sorted unique category names — useful for UI dropdown population."""
    seen: set[str] = set()
    for k in _store:
        cat = k.split("|||")[0]
        seen.add(cat)
    return sorted(seen)


def all_markets() -> list[str]:
    """Sorted unique market names."""
    seen: set[str] = set()
    for k in _store:
        mkt = k.split("|||")[1]
        seen.add(mkt)
    return sorted(seen)
