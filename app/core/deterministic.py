"""
app/core/deterministic.py — Layer 1: Deterministic Risk & Intervention Engine
──────────────────────────────────────────────────────────────────────────────
Produces a fully deterministic evaluation of a shipment given:
  - user-supplied ShipmentInput
  - benchmark stats (looked up from pre-computed benchmarks.json)

Outputs a Layer1Result dataclass that is passed verbatim to Layer 2 (LLM).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional

from app.core.config import get_expedite_multiplier, settings
from app.core import benchmarks as bm_store


# ---------------------------------------------------------------------------
# Output dataclass
# ---------------------------------------------------------------------------

@dataclass
class Layer1Result:
    # Core metrics
    delay_days: float
    financial_exposure: float
    risk_score: float                   # 0–100

    # Recommendation
    recommendation: str                 # EXPEDITE | DISCOUNT | MONITOR | NO_ACTION
    intervention_cost_estimate: float   # estimated cost of the recommended action

    # Confidence
    confidence_tier: str                # HIGH | MEDIUM | LOW

    # Guardrail evaluation
    guardrail_flags: List[str] = field(default_factory=list)

    # Benchmark context (forwarded to LLM prompt for richer reasoning)
    benchmark: Optional[dict] = field(default=None)

    # Expedite-specific
    expedite_multiplier: Optional[float] = field(default=None)
    expedite_cost: Optional[float] = field(default=None)
    max_discount_amount: float = 0.0


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def evaluate(
    order_item_total: float,
    profit_ratio: float,
    days_scheduled: float,
    days_actual_estimate: float,
    shipping_mode: str,
    market: str,
    category_name: str,
    customer_segment: str = "",
) -> Layer1Result:
    """Run the deterministic evaluation and return a Layer1Result."""

    # ── 1. Raw delay ─────────────────────────────────────────────────────────
    delay_days = days_actual_estimate - days_scheduled

    # ── 2. Benchmark lookup (with weighted fallback) ──────────────────────────
    benchmark = bm_store.lookup(category_name, market)
    avg_scheduled = benchmark["avg_scheduled_days"] if benchmark else max(days_scheduled, 1.0)
    avg_delay = benchmark["avg_delay_days"] if benchmark else 0.0
    benchmark_late_rate = benchmark["late_delivery_rate"] if benchmark else 0.5
    benchmark_profit_ratio = benchmark["avg_profit_ratio"] if benchmark else profit_ratio
    sample_size = benchmark["sample_size"] if benchmark else 0

    # ── 3. Financial exposure ─────────────────────────────────────────────────
    # delay_factor amplifies exposure proportionally to how late vs. schedule
    if avg_scheduled > 0:
        delay_factor = 1.0 + max(delay_days, 0.0) / avg_scheduled
    else:
        delay_factor = 1.0

    # Negative profit ratio means the order is already loss-making; treat
    # absolute value as the "at risk" margin and multiply by 1.5 to flag urgency.
    effective_profit_ratio = (
        abs(profit_ratio) * 1.5 if profit_ratio < 0 else profit_ratio
    )
    financial_exposure = order_item_total * effective_profit_ratio * delay_factor
    financial_exposure = round(max(financial_exposure, 0.0), 4)

    # ── 4. Risk score (0–100) ─────────────────────────────────────────────────
    # Component 1: delay severity (40 pts)
    delay_ratio = max(delay_days, 0.0) / max(avg_scheduled, 1.0)
    c_delay = min(delay_ratio * 40.0, 40.0)

    # Component 2: historical late-delivery rate for this category+market (25 pts)
    c_history = benchmark_late_rate * 25.0

    # Component 3: financial exposure normalised to $0–$500 range (20 pts)
    c_financial = min(financial_exposure / 500.0, 1.0) * 20.0

    # Component 4: profit margin sensitivity (15 pts)
    # Low/negative margins score higher — already-thin margins can't absorb extra costs.
    margin_risk = 1.0 - max(min(profit_ratio, 1.0), -0.5)   # maps [-0.5,1] → [0,1.5], capped at 1
    margin_risk = min(margin_risk, 1.0)
    c_margin = margin_risk * 15.0

    risk_score = round(min(c_delay + c_history + c_financial + c_margin, 100.0), 2)

    # ── 5. Intervention cost estimates ───────────────────────────────────────
    expedite_mult = get_expedite_multiplier(shipping_mode, market)
    expedite_cost = (
        round(order_item_total * expedite_mult, 4) if expedite_mult is not None else None
    )
    max_discount_amount = round(order_item_total * settings.max_discount_pct, 4)

    # ── 6. Guardrails check ───────────────────────────────────────────────────
    guardrail_flags: List[str] = []

    can_expedite = False
    if expedite_mult is None:
        guardrail_flags.append("EXPEDITE_NOT_APPLICABLE:SAME_DAY_OR_UNKNOWN_MODE")
    elif delay_days <= settings.min_delay_days_for_expedite:
        guardrail_flags.append(
            f"EXPEDITE_BLOCKED:DELAY_TOO_SMALL({delay_days:.2f}d≤{settings.min_delay_days_for_expedite}d)"
        )
    elif financial_exposure <= 0:
        guardrail_flags.append("EXPEDITE_BLOCKED:ZERO_FINANCIAL_EXPOSURE")
    elif expedite_cost is not None and expedite_cost >= financial_exposure * settings.expedite_cost_threshold_ratio:
        guardrail_flags.append(
            f"EXPEDITE_BLOCKED:COST_EXCEEDS_THRESHOLD"
            f"(${expedite_cost:.2f}>=${financial_exposure * settings.expedite_cost_threshold_ratio:.2f})"
        )
    else:
        can_expedite = True

    if profit_ratio < 0:
        guardrail_flags.append(f"NEGATIVE_PROFIT_RATIO:{profit_ratio:.4f}")

    if sample_size < 20:
        guardrail_flags.append(f"LOW_BENCHMARK_SAMPLE:{sample_size}")

    # ── 7. Recommendation logic ───────────────────────────────────────────────
    if delay_days <= 0:
        recommendation = "NO_ACTION"
        intervention_cost = 0.0
    elif can_expedite and expedite_cost is not None:
        recommendation = "EXPEDITE"
        intervention_cost = expedite_cost
    elif financial_exposure > 0:
        recommendation = "DISCOUNT"
        intervention_cost = max_discount_amount
    else:
        recommendation = "MONITOR"
        intervention_cost = 0.0

    # ── 8. Confidence tier ────────────────────────────────────────────────────
    boundary_expedite = (
        expedite_cost is not None
        and financial_exposure > 0
        and 0.70 <= (expedite_cost / financial_exposure) < 0.80
    )
    if (
        sample_size >= 100
        and risk_score >= 60
        and delay_days > 0
        and not boundary_expedite
    ):
        confidence_tier = "HIGH"
    elif sample_size < 20 or boundary_expedite or (delay_days < 0.5 and risk_score < 40):
        confidence_tier = "LOW"
    else:
        confidence_tier = "MEDIUM"

    return Layer1Result(
        delay_days=round(delay_days, 3),
        financial_exposure=financial_exposure,
        risk_score=risk_score,
        recommendation=recommendation,
        intervention_cost_estimate=round(intervention_cost, 4),
        confidence_tier=confidence_tier,
        guardrail_flags=guardrail_flags,
        benchmark=benchmark,
        expedite_multiplier=expedite_mult,
        expedite_cost=expedite_cost,
        max_discount_amount=max_discount_amount,
    )
