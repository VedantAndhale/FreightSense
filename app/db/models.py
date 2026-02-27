from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.db.database import get_db


# ---------------------------------------------------------------------------
# Evaluations
# ---------------------------------------------------------------------------

async def insert_evaluation(
    input_json: str,
    risk_score: float,
    financial_exposure: float,
    layer1_recommendation: str,
    llm_recommendation: str,
    confidence_score: float,
    confidence_tier: str,
    reasoning: str,
    guardrail_flags: List[str],
) -> int:
    """Insert a new evaluation row and return its generated id."""
    async with get_db() as db:
        cursor = await db.execute(
            """
            INSERT INTO evaluations
              (input_json, risk_score, financial_exposure,
               layer1_recommendation, llm_recommendation,
               confidence_score, confidence_tier, reasoning, guardrail_flags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                input_json,
                risk_score,
                financial_exposure,
                layer1_recommendation,
                llm_recommendation,
                confidence_score,
                confidence_tier,
                reasoning,
                json.dumps(guardrail_flags),
            ),
        )
        await db.commit()
        return cursor.lastrowid  # type: ignore[return-value]


async def get_evaluation(evaluation_id: int) -> Optional[Dict[str, Any]]:
    """Fetch a single evaluation row by id, or None if not found."""
    async with get_db() as db:
        async with db.execute(
            "SELECT * FROM evaluations WHERE id = ?", (evaluation_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def set_evaluation_status(evaluation_id: int, status: str) -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE evaluations SET status = ? WHERE id = ?",
            (status, evaluation_id),
        )
        await db.commit()


# ---------------------------------------------------------------------------
# Overrides
# ---------------------------------------------------------------------------

async def get_overrides_for_evaluation(evaluation_id: int) -> List[Dict[str, Any]]:
    """Return all override rows for an evaluation, oldest first."""
    async with get_db() as db:
        async with db.execute(
            """
            SELECT id, evaluation_id, timestamp,
                   override_decision, override_reason, outcome_notes
            FROM overrides
            WHERE evaluation_id = ?
            ORDER BY timestamp ASC
            """,
            (evaluation_id,),
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


async def count_overrides(evaluation_id: int) -> int:
    """Return how many override rows exist for a given evaluation."""
    async with get_db() as db:
        async with db.execute(
            "SELECT COUNT(*) FROM overrides WHERE evaluation_id = ?", (evaluation_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return int(row[0]) if row else 0


async def insert_override(
    evaluation_id: int,
    override_decision: str,
    override_reason: str = "",
    outcome_notes: str = "",
) -> int:
    """Insert an override row and update the parent evaluation status."""
    async with get_db() as db:
        cursor = await db.execute(
            """
            INSERT INTO overrides
              (evaluation_id, override_decision, override_reason, outcome_notes)
            VALUES (?, ?, ?, ?)
            """,
            (evaluation_id, override_decision, override_reason, outcome_notes),
        )
        await db.execute(
            "UPDATE evaluations SET status = ? WHERE id = ?",
            (f"OVERRIDDEN:{override_decision}", evaluation_id),
        )
        await db.commit()
        return cursor.lastrowid  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

async def get_audit_log(limit: int = 50) -> List[Dict[str, Any]]:
    """Return the most recent `limit` evaluations joined with their override (if any)."""
    async with get_db() as db:
        async with db.execute(
            """
            SELECT
                e.id,
                e.timestamp,
                e.input_json,
                e.risk_score,
                e.financial_exposure,
                e.layer1_recommendation,
                e.llm_recommendation,
                e.confidence_score,
                e.confidence_tier,
                e.reasoning,
                e.guardrail_flags,
                e.status,
                o.override_decision,
                o.override_reason,
                o.outcome_notes,
                o.timestamp AS override_timestamp
            FROM evaluations e
            LEFT JOIN overrides o ON o.evaluation_id = e.id
            ORDER BY e.id DESC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]
