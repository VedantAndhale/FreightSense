"""
app/api/schemas.py — Pydantic I/O models for all API endpoints
"""
from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Inbound
# ---------------------------------------------------------------------------

class ShipmentInput(BaseModel):
    order_id: str = Field(default="", max_length=50)
    customer_segment: Literal["Consumer", "Corporate", "Home Office"]
    market: Literal["USCA", "Europe", "LATAM", "Pacific Asia", "Africa"]
    category_name: str = Field(min_length=1, max_length=100)
    shipping_mode: Literal["Standard Class", "Second Class", "First Class", "Same Day"]
    days_scheduled: float = Field(gt=0, le=30)
    days_actual_estimate: float = Field(gt=0, le=60)
    order_item_total: float = Field(gt=0, le=100_000)
    profit_ratio: float = Field(ge=-1.0, le=1.0)

    @field_validator("order_id", mode="before")
    @classmethod
    def default_order_id(cls, v: str) -> str:
        return v.strip() if v and v.strip() else ""


class OverrideRequest(BaseModel):
    override_decision: Literal["ACCEPT", "REJECT", "CUSTOM"]
    override_reason: str = Field(min_length=1, max_length=500)
    outcome_notes: str = Field(default="", max_length=1000)


# ---------------------------------------------------------------------------
# Outbound
# ---------------------------------------------------------------------------

class EvaluationResponse(BaseModel):
    evaluation_id: int
    # Layer 1
    delay_days: float
    risk_score: float
    financial_exposure: float
    confidence_tier: str
    layer1_recommendation: str
    layer1_intervention_cost: float
    # Layer 2
    llm_recommendation: str
    confidence_score: float
    reasoning: str
    estimated_cost_saving: float
    # Combined
    guardrail_flags: List[str]
    llm_available: bool
    layers_disagree: bool           # True when L1 rec != LLM rec → UI shows disagreement badge


class OverrideResponse(BaseModel):
    override_id: int
    evaluation_id: int
    override_decision: str
    override_count: int             # total overrides on this evaluation (shows revision history depth)
    message: str


class AuditEntry(BaseModel):
    # Evaluation fields
    id: int
    timestamp: str
    input_json: str                 # raw JSON string of the original ShipmentInput
    risk_score: float
    financial_exposure: float
    layer1_recommendation: str
    llm_recommendation: str
    confidence_score: float
    confidence_tier: str
    reasoning: str
    guardrail_flags: str            # JSON string as stored in DB
    status: str
    layers_disagree: bool
    # Override fields (nullable — None if no override yet)
    override_decision: Optional[str] = None
    override_reason: Optional[str] = None
    outcome_notes: Optional[str] = None
    override_timestamp: Optional[str] = None


class AuditResponse(BaseModel):
    total: int
    entries: List[AuditEntry]


class MetaResponse(BaseModel):
    categories: List[str]
    markets: List[str]


# ---------------------------------------------------------------------------
# Override history (B2 — full revision trail per evaluation)
# ---------------------------------------------------------------------------

class OverrideHistoryEntry(BaseModel):
    override_id: int
    timestamp: str
    override_decision: str
    override_reason: str
    outcome_notes: str


class OverrideHistoryResponse(BaseModel):
    evaluation_id: int
    count: int
    overrides: List[OverrideHistoryEntry]
