from __future__ import annotations

from typing import Dict
from pydantic_settings import BaseSettings, SettingsConfigDict


# ---------------------------------------------------------------------------
# Tiered expedite-cost multiplier table  (fraction of order_item_total)
# Keys: (shipping_mode_normalised, market_group)
# "same_day" is intentionally absent — already the fastest option.
# ---------------------------------------------------------------------------
EXPEDITE_MULTIPLIERS: Dict[str, Dict[str, float]] = {
    "standard class": {
        "usca": 0.18,
        "europe": 0.25,
        "latam": 0.25,
        "pacific asia": 0.32,
        "africa": 0.32,
    },
    "second class": {
        "usca": 0.14,
        "europe": 0.14,
        "latam": 0.14,
        "pacific asia": 0.14,
        "africa": 0.14,
    },
    "first class": {
        "usca": 0.10,
        "europe": 0.10,
        "latam": 0.10,
        "pacific asia": 0.10,
        "africa": 0.10,
    },
}


def get_expedite_multiplier(shipping_mode: str, market: str) -> float | None:
    """Return the expedite cost multiplier for a given mode+market pair.

    Returns None for Same Day (no expedite option) or unknown combinations
    (caller should treat None as 'expedite not applicable').
    """
    mode_key = shipping_mode.lower().strip()
    market_key = market.lower().strip()

    if mode_key == "same day":
        return None

    mode_table = EXPEDITE_MULTIPLIERS.get(mode_key)
    if mode_table is None:
        return None

    # Fall back to a default if the exact market isn't listed
    return mode_table.get(market_key, mode_table.get("usca", 0.20))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- LLM ---
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    groq_timeout_seconds: int = 30

    # --- Database ---
    database_url: str = "shipment_audit.db"

    # --- Guardrails ---
    max_discount_pct: float = 0.15          # 15% of order_item_total
    min_delay_days_for_expedite: float = 1.0
    expedite_cost_threshold_ratio: float = 0.80  # expedite cost must be < exposure * this

    # --- Benchmarks ---
    benchmarks_path: str = "data/benchmarks.json"


settings = Settings()
