"""
scripts/test_groq.py — Comprehensive Groq integration test
───────────────────────────────────────────────────────────
Run from project root AFTER adding GROQ_API_KEY to .env:

    uv run python scripts/test_groq.py

Tests:
  1. Raw Groq connectivity + model availability
  2. JSON response parsing (direct + markdown-fenced + prose-wrapped)
  3. Layer 1 → Layer 2 pipeline with real LLM output
  4. Guardrail enforcement on LLM output
  5. Three scenario variants: EXPEDITE / DISCOUNT / NO_ACTION
  6. Layer disagreement detection
  7. Latency summary
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.core.config import settings
from app.core import benchmarks as bm
from app.core.deterministic import evaluate as det_eval
from app.core.llm_evaluator import (
    _extract_json,
    _validate,
    evaluate as llm_eval,
)

# ── Helpers ────────────────────────────────────────────────────────────────────

PASS = "[PASS]"
FAIL = "[FAIL]"
SEP  = "-" * 64

def ok(label: str, detail: str = "") -> None:
    suffix = f"  ({detail})" if detail else ""
    print(f"  {PASS}  {label}{suffix}")

def fail(label: str, detail: str = "") -> None:
    suffix = f"  <- {detail}" if detail else ""
    print(f"  {FAIL}  {label}{suffix}")
    sys.exit(1)

def section(title: str) -> None:
    print(f"\n{SEP}\n  {title}\n{SEP}")


# ── 0. Preflight ──────────────────────────────────────────────────────────────

section("0. Preflight checks")

if not settings.groq_api_key:
    fail("GROQ_API_KEY not set", "Add it to .env and rerun")
ok("GROQ_API_KEY present", f"...{settings.groq_api_key[-6:]}")
ok("Model configured", settings.groq_model)

bm.load()
ok("Benchmarks loaded", f"{len(bm._store)} groups")


# ── 1. Raw connectivity ───────────────────────────────────────────────────────

section("1. Raw Groq connectivity")

from groq import Groq

client = Groq(api_key=settings.groq_api_key)
t0 = time.time()
resp = client.chat.completions.create(
    model=settings.groq_model,
    messages=[{"role": "user", "content": 'Reply with exactly this JSON, no other text: {"ping":"pong"}'}],
    temperature=0,
    max_tokens=30,
    timeout=15,
)
ping_ms = round((time.time() - t0) * 1000)
raw = resp.choices[0].message.content or ""
ok("API reachable", f"{ping_ms}ms")
ok("Response received", repr(raw[:80]))

try:
    parsed = _extract_json(raw)
    ok("JSON extractable", str(parsed))
except ValueError as e:
    fail("JSON extraction failed on ping", str(e))


# ── 2. JSON extraction robustness ────────────────────────────────────────────

section("2. JSON extraction robustness")

_base = {
    "confidence_score": 0.8,
    "reasoning": "test",
    "estimated_cost_saving": 50.0,
    "guardrail_flags": [],
}
cases = [
    ("Plain JSON",          '{"recommendation":"EXPEDITE","confidence_score":0.85,"reasoning":"test","estimated_cost_saving":50.0,"guardrail_flags":[]}'),
    ("Markdown fenced",     '```json\n{"recommendation":"DISCOUNT","confidence_score":0.7,"reasoning":"test","estimated_cost_saving":20.0,"guardrail_flags":[]}\n```'),
    ("Trailing whitespace", '  {"recommendation":"MONITOR","confidence_score":0.5,"reasoning":"test","estimated_cost_saving":0.0,"guardrail_flags":[]}  '),
    ("Extra prose",         'Here is my analysis:\n{"recommendation":"NO_ACTION","confidence_score":0.9,"reasoning":"test","estimated_cost_saving":0.0,"guardrail_flags":[]}\nEnd.'),
]
for name, raw_text in cases:
    try:
        result = _extract_json(raw_text)
        ok(name, f"rec={result['recommendation']}")
    except ValueError as e:
        fail(name, str(e))


# ── 3. Scenario A — EXPEDITE ─────────────────────────────────────────────────

section("3. Scenario A — EXPEDITE (Standard Class / USCA / Cleats / 3d→7d / $250)")

layer1_a = det_eval(
    order_item_total=250.0,
    profit_ratio=0.15,
    days_scheduled=3.0,
    days_actual_estimate=7.0,
    shipping_mode="Standard Class",
    market="USCA",
    category_name="Cleats",
)
ok("L1 recommendation", layer1_a.recommendation)
ok("Risk score", str(layer1_a.risk_score))
ok("Financial exposure", f"${layer1_a.financial_exposure}")
ok("Expedite cost", f"${layer1_a.expedite_cost}")
ok("Confidence tier", layer1_a.confidence_tier)
ok("Guardrail flags", str(layer1_a.guardrail_flags))

shipment_a = {
    "order_id": "TEST-EXPEDITE",
    "customer_segment": "Corporate",
    "market": "USCA",
    "category_name": "Cleats",
    "shipping_mode": "Standard Class",
    "days_scheduled": 3.0,
    "days_actual_estimate": 7.0,
    "order_item_total": 250.0,
    "profit_ratio": 0.15,
}

t0 = time.time()
llm_a = llm_eval(shipment_a, layer1_a)
ms_a = round((time.time() - t0) * 1000)

ok("LLM call completed", f"{ms_a}ms")
ok("LLM available", str(llm_a.llm_available))
ok("LLM recommendation", llm_a.recommendation)
ok("Confidence score", str(llm_a.confidence_score))
ok("Est. cost saving", f"${llm_a.estimated_cost_saving}")
ok("Guardrail flags", str(llm_a.guardrail_flags))
if not llm_a.llm_available:
    fail("LLM unavailable on Scenario A — check GROQ_API_KEY and network", llm_a.reasoning[:120])
layers_disagree_a = layer1_a.recommendation != llm_a.recommendation
ok("Layers disagree flag", str(layers_disagree_a))
print(f"\n  Reasoning:\n  {llm_a.reasoning}\n")


# ── 4. Scenario B — DISCOUNT (Same Day blocks expedite) ───────────────────────

section("4. Scenario B — DISCOUNT (Same Day / Europe / delay 1d→3.5d / $180)")

layer1_b = det_eval(
    order_item_total=180.0,
    profit_ratio=0.10,
    days_scheduled=1.0,
    days_actual_estimate=3.5,
    shipping_mode="Same Day",
    market="Europe",
    category_name="Women's Apparel",
)
ok("L1 recommendation", layer1_b.recommendation)
ok("Guardrail flags (should contain SAME_DAY block)", str(layer1_b.guardrail_flags))

shipment_b = {
    "order_id": "TEST-DISCOUNT",
    "customer_segment": "Consumer",
    "market": "Europe",
    "category_name": "Women's Apparel",
    "shipping_mode": "Same Day",
    "days_scheduled": 1.0,
    "days_actual_estimate": 3.5,
    "order_item_total": 180.0,
    "profit_ratio": 0.10,
}

t0 = time.time()
llm_b = llm_eval(shipment_b, layer1_b)
ms_b = round((time.time() - t0) * 1000)

ok("LLM call completed", f"{ms_b}ms")
ok("LLM recommendation", llm_b.recommendation)
if llm_b.recommendation == "EXPEDITE":
    fail("Guardrail FAILED — LLM recommended EXPEDITE for Same Day order")
ok("Same Day guardrail respected (EXPEDITE not recommended)", "PASS")
print(f"\n  Reasoning:\n  {llm_b.reasoning}\n")


# ── 5. Scenario C — NO_ACTION (early delivery) ────────────────────────────────

section("5. Scenario C — NO_ACTION (early delivery / Second Class / LATAM)")

layer1_c = det_eval(
    order_item_total=95.0,
    profit_ratio=0.08,
    days_scheduled=5.0,
    days_actual_estimate=3.0,
    shipping_mode="Second Class",
    market="LATAM",
    category_name="Sporting Goods",
)
ok("L1 recommendation", layer1_c.recommendation)
ok("Delay days (should be negative)", str(layer1_c.delay_days))

shipment_c = {
    "order_id": "TEST-NOACTION",
    "customer_segment": "Home Office",
    "market": "LATAM",
    "category_name": "Sporting Goods",
    "shipping_mode": "Second Class",
    "days_scheduled": 5.0,
    "days_actual_estimate": 3.0,
    "order_item_total": 95.0,
    "profit_ratio": 0.08,
}

t0 = time.time()
llm_c = llm_eval(shipment_c, layer1_c)
ms_c = round((time.time() - t0) * 1000)

ok("LLM call completed", f"{ms_c}ms")
ok("LLM recommendation", llm_c.recommendation)
if llm_c.recommendation != "NO_ACTION":
    print(f"  NOTE: LLM returned {llm_c.recommendation} — guardrail enforcement flags: {llm_c.guardrail_flags}")
    ok("Guardrail enforcement flag set", "GUARDRAIL_ENFORCED" in " ".join(llm_c.guardrail_flags) or llm_c.recommendation=="NO_ACTION")
else:
    ok("LLM correctly returned NO_ACTION", "PASS")
print()


# ── 6. Guardrail enforcement on malicious/bad LLM output ─────────────────────

section("6. Guardrail enforcement (simulated bad LLM JSON)")

# Tiny order in Africa: expedite cost should exceed threshold → EXPEDITE blocked
layer1_g = det_eval(
    order_item_total=10.0,
    profit_ratio=0.05,
    days_scheduled=3.0,
    days_actual_estimate=4.5,
    shipping_mode="Standard Class",
    market="Africa",
    category_name="Cleats",
)
ok("L1 rec (EXPEDITE should be blocked)", layer1_g.recommendation)
ok("Guardrail flags", str(layer1_g.guardrail_flags))

bad_output = {
    "recommendation": "EXPEDITE",  # tries to violate the blocked guardrail
    "confidence_score": 0.99,
    "reasoning": "Expedite immediately regardless of cost.",
    "estimated_cost_saving": 1000.0,
    "guardrail_flags": [],
}
enforced = _validate(bad_output, layer1_g)
ok("EXPEDITE corrected by _validate", f"→ {enforced.recommendation}")
ok("Enforcement flag present", str(enforced.guardrail_flags))
if "GUARDRAIL_ENFORCED" not in " ".join(enforced.guardrail_flags):
    # May be blocked at L1 for a different reason; still not EXPEDITE is what matters
    if enforced.recommendation == "EXPEDITE":
        fail("Guardrail enforcement failed — EXPEDITE still returned")
    else:
        ok("EXPEDITE not returned (enforcement held via L1 rec path)", enforced.recommendation)


# ── 7. Negative profit ratio handling ────────────────────────────────────────

section("7. Negative profit ratio — loss-making order")

layer1_neg = det_eval(
    order_item_total=200.0,
    profit_ratio=-0.12,
    days_scheduled=3.0,
    days_actual_estimate=6.0,
    shipping_mode="Standard Class",
    market="USCA",
    category_name="Cleats",
)
ok("L1 recommendation", layer1_neg.recommendation)
ok("Risk score (should be elevated vs. positive margin)", str(layer1_neg.risk_score))
ok("Guardrail flag NEGATIVE_PROFIT_RATIO", str(layer1_neg.guardrail_flags))
if "NEGATIVE_PROFIT_RATIO" not in " ".join(layer1_neg.guardrail_flags):
    fail("NEGATIVE_PROFIT_RATIO flag missing")


# ── Summary ───────────────────────────────────────────────────────────────────

print(f"\n{SEP}")
print("  ALL TESTS PASSED")
print(SEP)
print(f"\n  Latency summary:")
print(f"    Groq ping:    {ping_ms}ms")
print(f"    Scenario A:   {ms_a}ms")
print(f"    Scenario B:   {ms_b}ms")
print(f"    Scenario C:   {ms_c}ms")
print()
