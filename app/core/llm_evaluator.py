"""
app/core/llm_evaluator.py — Layer 2: Groq LLM Scenario Evaluator
─────────────────────────────────────────────────────────────────
Receives the full Layer 1 result + original shipment context,
calls Groq (llama-3.3-70b-versatile), and returns a structured
LLMResult with recommendation, confidence score, reasoning, and
any additional guardrail flags the model detected.

Fallback: if Groq is unreachable or JSON parsing fails, returns a
degraded result that mirrors Layer 1 so the system stays operational.
"""

from __future__ import annotations

import json
import re
import logging
from dataclasses import dataclass, field
from typing import List

from groq import Groq, APIError, APITimeoutError, APIConnectionError

from app.core.config import settings
from app.core.deterministic import Layer1Result

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Output dataclass
# ---------------------------------------------------------------------------

@dataclass
class LLMResult:
    recommendation: str           # EXPEDITE | DISCOUNT | MONITOR | NO_ACTION
    confidence_score: float        # 0.0 – 1.0 (LLM self-reported)
    reasoning: str
    estimated_cost_saving: float
    guardrail_flags: List[str] = field(default_factory=list)
    llm_available: bool = True     # False when falling back to Layer 1


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------

def _system_prompt(max_discount_pct: float, expedite_threshold: float) -> str:
    discount_pct_display = int(max_discount_pct * 100)
    threshold_pct_display = int(expedite_threshold * 100)
    return f"""You are an expert supply chain risk analyst helping operations teams make
financially optimal decisions about delayed shipments.

HARD GUARDRAILS — you MUST enforce these unconditionally:
1. Never recommend a discount exceeding {discount_pct_display}% of the order total.
2. Never recommend expedited shipping for a Same Day order (already the fastest option).
3. Never recommend any intervention whose estimated cost exceeds {threshold_pct_display}% of the financial exposure.
4. If delay_days <= 0, the only valid recommendation is NO_ACTION.

AVAILABLE RECOMMENDATIONS (choose exactly one):
- EXPEDITE     : Upgrade carrier or route to recover the delay
- DISCOUNT     : Offer customer a compensatory discount
- MONITOR      : Flag for human review, no immediate action
- NO_ACTION    : No intervention needed

RESPONSE FORMAT — reply with valid JSON only, no markdown fencing, no extra text:
{{
  "recommendation": "EXPEDITE | DISCOUNT | MONITOR | NO_ACTION",
  "confidence_score": <float 0.0–1.0>,
  "reasoning": "<concise explanation, 2–4 sentences>",
  "estimated_cost_saving": <float, estimated $ saved vs. doing nothing>,
  "guardrail_flags": ["<flag if any guardrail nearly triggered>"]
}}"""


def _user_prompt(
    shipment: dict,
    layer1: Layer1Result,
) -> str:
    benchmark = layer1.benchmark or {}
    flags_text = ", ".join(layer1.guardrail_flags) if layer1.guardrail_flags else "none"
    expedite_line = (
        f"  expedite_cost_estimate : ${layer1.expedite_cost:.2f} "
        f"(multiplier: {layer1.expedite_multiplier:.0%})"
        if layer1.expedite_cost is not None
        else "  expedite_cost_estimate : N/A (mode not eligible)"
    )

    return f"""SHIPMENT DETAILS
  order_id            : {shipment.get('order_id', 'N/A')}
  customer_segment    : {shipment.get('customer_segment')}
  market              : {shipment.get('market')}
  category            : {shipment.get('category_name')}
  shipping_mode       : {shipment.get('shipping_mode')}
  days_scheduled      : {shipment.get('days_scheduled')}
  days_actual_estimate: {shipment.get('days_actual_estimate')}  ← user estimate, not confirmed
  order_item_total    : ${shipment.get('order_item_total', 0):.2f}
  profit_ratio        : {shipment.get('profit_ratio', 0):.4f}

LAYER 1 DETERMINISTIC ANALYSIS
  delay_days          : {layer1.delay_days:.2f} days
  financial_exposure  : ${layer1.financial_exposure:.2f}
  risk_score          : {layer1.risk_score:.1f} / 100
  confidence_tier     : {layer1.confidence_tier}
  layer1_recommendation: {layer1.recommendation}
  max_discount_allowed: ${layer1.max_discount_amount:.2f}
{expedite_line}
  guardrail_flags     : {flags_text}

CATEGORY+MARKET BENCHMARKS (historical data, n={benchmark.get('sample_size', 0):,})
  avg_scheduled_days  : {benchmark.get('avg_scheduled_days', 'N/A')}
  avg_actual_days     : {benchmark.get('avg_actual_days', 'N/A')}
  avg_delay_days      : {benchmark.get('avg_delay_days', 'N/A')}
  late_delivery_rate  : {f"{benchmark['late_delivery_rate']:.1%}" if isinstance(benchmark.get('late_delivery_rate'), (int, float)) else 'N/A'} of orders
  avg_profit_ratio    : {benchmark.get('avg_profit_ratio', 'N/A')}
  avg_order_total     : ${benchmark.get('avg_order_item_total', 0):.2f}

Based on all of the above, provide your recommendation and reasoning."""


# ---------------------------------------------------------------------------
# JSON extraction (handles raw JSON or model wrapping it in markdown fences)
# ---------------------------------------------------------------------------

def _extract_json(raw: str) -> dict:
    # Try direct parse first
    try:
        return json.loads(raw.strip())
    except json.JSONDecodeError:
        pass

    # Strip markdown fences then retry
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Could not extract valid JSON from LLM response: {raw[:300]!r}")


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

_VALID_RECS = {"EXPEDITE", "DISCOUNT", "MONITOR", "NO_ACTION"}


def _validate(data: dict, layer1: Layer1Result) -> LLMResult:
    """Validate parsed LLM JSON and coerce types.  Falls back to Layer 1 rec if invalid."""
    rec = str(data.get("recommendation", "")).upper().strip()
    if rec not in _VALID_RECS:
        rec = layer1.recommendation

    score = float(data.get("confidence_score", 0.5))
    score = max(0.0, min(1.0, score))

    reasoning = str(data.get("reasoning", "")).strip() or "No reasoning provided."
    cost_saving = float(data.get("estimated_cost_saving", 0.0))
    flags = [str(f) for f in data.get("guardrail_flags", [])]

    # Enforce hard guardrails on the LLM output too
    enforcement_flags = list(flags)
    if layer1.delay_days <= 0 and rec != "NO_ACTION":
        rec = "NO_ACTION"
        enforcement_flags.append("GUARDRAIL_ENFORCED:NO_ACTION_FOR_NON_DELAYED")

    if (
        rec == "EXPEDITE"
        and layer1.expedite_cost is not None
        and layer1.financial_exposure > 0
        and layer1.expedite_cost >= layer1.financial_exposure * settings.expedite_cost_threshold_ratio
    ):
        rec = "DISCOUNT"
        enforcement_flags.append("GUARDRAIL_ENFORCED:EXPEDITE_COST_EXCEEDED_THRESHOLD")

    return LLMResult(
        recommendation=rec,
        confidence_score=round(score, 4),
        reasoning=reasoning,
        estimated_cost_saving=round(cost_saving, 4),
        guardrail_flags=enforcement_flags,
        llm_available=True,
    )


# ---------------------------------------------------------------------------
# Fallback result
# ---------------------------------------------------------------------------

def _fallback(layer1: Layer1Result, reason: str) -> LLMResult:
    logger.warning("LLM fallback triggered: %s", reason)
    return LLMResult(
        recommendation=layer1.recommendation,
        confidence_score=0.0,
        reasoning=f"LLM unavailable — falling back to deterministic recommendation. Reason: {reason}",
        estimated_cost_saving=0.0,
        guardrail_flags=["LLM_UNAVAILABLE"],
        llm_available=False,
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def evaluate(shipment: dict, layer1: Layer1Result) -> LLMResult:
    """Call Groq and return a structured LLMResult.

    Always returns a valid result — falls back to Layer 1 on any failure.
    """
    client = Groq(api_key=settings.groq_api_key)

    system = _system_prompt(settings.max_discount_pct, settings.expedite_cost_threshold_ratio)
    user = _user_prompt(shipment, layer1)

    try:
        response = client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=0.2,        # Low temperature for consistent, factual output
            max_tokens=512,
            timeout=settings.groq_timeout_seconds,
        )
    except APITimeoutError:
        return _fallback(layer1, "Groq API timed out")
    except APIConnectionError as e:
        return _fallback(layer1, f"Groq connection error: {e}")
    except APIError as e:
        return _fallback(layer1, f"Groq API error {e.status_code}: {e.message}")
    except Exception as e:
        return _fallback(layer1, f"Unexpected error: {e}")

    raw_content = response.choices[0].message.content or ""

    try:
        data = _extract_json(raw_content)
    except ValueError as e:
        return _fallback(layer1, str(e))

    try:
        return _validate(data, layer1)
    except Exception as e:
        return _fallback(layer1, f"Validation error: {e}")
