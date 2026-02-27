"""
app/api/routes.py — FastAPI router: all 4 API endpoints
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import List

from fastapi import APIRouter, HTTPException, Query

from app.api.schemas import (
    AuditEntry,
    AuditResponse,
    EvaluationResponse,
    MetaResponse,
    OverrideHistoryEntry,
    OverrideHistoryResponse,
    OverrideRequest,
    OverrideResponse,
    ShipmentInput,
)
from app.core import benchmarks
from app.core import deterministic
from app.core import llm_evaluator
from app.db import models

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# POST /api/evaluate
# ---------------------------------------------------------------------------

@router.post("/evaluate", response_model=EvaluationResponse, status_code=201)
async def evaluate_shipment(payload: ShipmentInput) -> EvaluationResponse:
    """Run Layer 1 (deterministic) → Layer 2 (LLM) and persist to audit log."""

    # Auto-generate order_id if blank
    order_id = payload.order_id or f"ORD-{uuid.uuid4().hex[:8].upper()}"

    # ── Layer 1 ──────────────────────────────────────────────────────────────
    layer1 = deterministic.evaluate(
        order_item_total=payload.order_item_total,
        profit_ratio=payload.profit_ratio,
        days_scheduled=payload.days_scheduled,
        days_actual_estimate=payload.days_actual_estimate,
        shipping_mode=payload.shipping_mode,
        market=payload.market,
        category_name=payload.category_name,
        customer_segment=payload.customer_segment,
    )

    # ── Layer 2 ──────────────────────────────────────────────────────────────
    shipment_dict = payload.model_dump()
    shipment_dict["order_id"] = order_id
    llm = llm_evaluator.evaluate(shipment_dict, layer1)

    # ── Merge guardrail flags (deduplicated, Layer 1 first) ──────────────────
    all_flags: List[str] = list(layer1.guardrail_flags)
    for f in llm.guardrail_flags:
        if f not in all_flags:
            all_flags.append(f)

    layers_disagree = layer1.recommendation != llm.recommendation

    # ── Persist ──────────────────────────────────────────────────────────────
    try:
        evaluation_id = await models.insert_evaluation(
            input_json=json.dumps(shipment_dict),
            risk_score=layer1.risk_score,
            financial_exposure=layer1.financial_exposure,
            layer1_recommendation=layer1.recommendation,
            llm_recommendation=llm.recommendation,
            confidence_score=llm.confidence_score,
            confidence_tier=layer1.confidence_tier,
            reasoning=llm.reasoning,
            guardrail_flags=all_flags,
        )
    except Exception as exc:
        logger.exception("DB insert failed")
        raise HTTPException(status_code=500, detail="Failed to persist evaluation.") from exc

    return EvaluationResponse(
        evaluation_id=evaluation_id,
        delay_days=layer1.delay_days,
        risk_score=layer1.risk_score,
        financial_exposure=layer1.financial_exposure,
        confidence_tier=layer1.confidence_tier,
        layer1_recommendation=layer1.recommendation,
        layer1_intervention_cost=layer1.intervention_cost_estimate,
        llm_recommendation=llm.recommendation,
        confidence_score=llm.confidence_score,
        reasoning=llm.reasoning,
        estimated_cost_saving=llm.estimated_cost_saving,
        guardrail_flags=all_flags,
        llm_available=llm.llm_available,
        layers_disagree=layers_disagree,
    )


# ---------------------------------------------------------------------------
# POST /api/override/{evaluation_id}
# ---------------------------------------------------------------------------

@router.post("/override/{evaluation_id}", response_model=OverrideResponse, status_code=201)
async def override_evaluation(
    evaluation_id: int,
    payload: OverrideRequest,
) -> OverrideResponse:
    """Log a human override decision for an evaluation.

    Multiple overrides are allowed — each appended to the audit trail to
    capture decision revisions over time.
    """
    # Verify the evaluation exists
    existing = await models.get_evaluation(evaluation_id)
    if existing is None:
        raise HTTPException(
            status_code=404,
            detail=f"Evaluation {evaluation_id} not found.",
        )

    try:
        override_id = await models.insert_override(
            evaluation_id=evaluation_id,
            override_decision=payload.override_decision,
            override_reason=payload.override_reason,
            outcome_notes=payload.outcome_notes,
        )
    except Exception as exc:
        logger.exception("Override insert failed")
        raise HTTPException(status_code=500, detail="Failed to save override.") from exc

    override_count = await models.count_overrides(evaluation_id)

    return OverrideResponse(
        override_id=override_id,
        evaluation_id=evaluation_id,
        override_decision=payload.override_decision,
        override_count=override_count,
        message=(
            f"Override #{override_count} recorded. "
            + ("Previous decision revised." if override_count > 1 else "Decision logged.")
        ),
    )


# ---------------------------------------------------------------------------
# GET /api/audit
# ---------------------------------------------------------------------------

@router.get("/audit", response_model=AuditResponse)
async def get_audit(
    limit: int = Query(default=50, ge=1, le=200),
) -> AuditResponse:
    """Return the most recent evaluations with their latest override status."""
    rows = await models.get_audit_log(limit=limit)

    entries: List[AuditEntry] = []
    for row in rows:
        # Deserialise guardrail_flags from JSON string back to list for layers_disagree check
        try:
            flags_list: List[str] = json.loads(row.get("guardrail_flags", "[]"))
        except (json.JSONDecodeError, TypeError):
            flags_list = []

        entries.append(
            AuditEntry(
                id=row["id"],
                timestamp=row["timestamp"],
                input_json=row["input_json"],
                risk_score=row["risk_score"],
                financial_exposure=row["financial_exposure"],
                layer1_recommendation=row["layer1_recommendation"],
                llm_recommendation=row["llm_recommendation"],
                confidence_score=row["confidence_score"],
                confidence_tier=row["confidence_tier"],
                reasoning=row["reasoning"],
                guardrail_flags=row["guardrail_flags"],
                status=row["status"],
                layers_disagree=row["layer1_recommendation"] != row["llm_recommendation"],
                override_decision=row.get("override_decision"),
                override_reason=row.get("override_reason"),
                outcome_notes=row.get("outcome_notes"),
                override_timestamp=row.get("override_timestamp"),
            )
        )

    return AuditResponse(total=len(entries), entries=entries)


# ---------------------------------------------------------------------------
# GET /api/meta
# ---------------------------------------------------------------------------

@router.get("/meta", response_model=MetaResponse)
async def get_meta() -> MetaResponse:
    """Return benchmark categories and markets for UI dropdown population."""
    return MetaResponse(
        categories=benchmarks.all_categories(),
        markets=benchmarks.all_markets(),
    )


# ---------------------------------------------------------------------------
# GET /api/overrides/{evaluation_id}  (B2 — full override history)
# ---------------------------------------------------------------------------

@router.get("/overrides/{evaluation_id}", response_model=OverrideHistoryResponse)
async def get_override_history(evaluation_id: int) -> OverrideHistoryResponse:
    """Return all override revisions for an evaluation, oldest first."""
    existing = await models.get_evaluation(evaluation_id)
    if existing is None:
        raise HTTPException(
            status_code=404,
            detail=f"Evaluation {evaluation_id} not found.",
        )

    rows = await models.get_overrides_for_evaluation(evaluation_id)
    return OverrideHistoryResponse(
        evaluation_id=evaluation_id,
        count=len(rows),
        overrides=[
            OverrideHistoryEntry(
                override_id=r["id"],
                timestamp=r["timestamp"],
                override_decision=r["override_decision"],
                override_reason=r["override_reason"],
                outcome_notes=r["outcome_notes"],
            )
            for r in rows
        ],
    )
