from __future__ import annotations

import aiosqlite
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from app.core.config import settings

# Module-level connection pool (one shared connection per process — sufficient
# for an internal single-user tool).  Initialised in get_db() on first use.
_DB_PATH = settings.database_url

_CREATE_EVALUATIONS = """
CREATE TABLE IF NOT EXISTS evaluations (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp             TEXT    NOT NULL DEFAULT (datetime('now')),
    input_json            TEXT    NOT NULL,
    risk_score            REAL    NOT NULL,
    financial_exposure    REAL    NOT NULL,
    layer1_recommendation TEXT    NOT NULL,
    llm_recommendation    TEXT    NOT NULL,
    confidence_score      REAL    NOT NULL,
    confidence_tier       TEXT    NOT NULL,
    reasoning             TEXT    NOT NULL,
    guardrail_flags       TEXT    NOT NULL DEFAULT '[]',
    status                TEXT    NOT NULL DEFAULT 'PENDING'
);
"""

_CREATE_OVERRIDES = """
CREATE TABLE IF NOT EXISTS overrides (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    evaluation_id     INTEGER NOT NULL REFERENCES evaluations(id),
    timestamp         TEXT    NOT NULL DEFAULT (datetime('now')),
    override_decision TEXT    NOT NULL,
    override_reason   TEXT    NOT NULL DEFAULT '',
    outcome_notes     TEXT    NOT NULL DEFAULT ''
);
"""


async def init_db() -> None:
    """Create tables if they do not already exist."""
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(_CREATE_EVALUATIONS)
        await db.execute(_CREATE_OVERRIDES)
        await db.commit()


@asynccontextmanager
async def get_db() -> AsyncGenerator[aiosqlite.Connection, None]:
    """Yield a per-request database connection with row_factory set."""
    async with aiosqlite.connect(_DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        yield db
