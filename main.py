"""
main.py — FastAPI application entry point
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.core import benchmarks
from app.db.database import init_db
from app.api.routes import router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──────────────────────────────────────────────────────────────
    logger.info("Loading benchmarks …")
    benchmarks.load()
    logger.info("Benchmarks loaded: %d groups", len(benchmarks._store))

    logger.info("Initialising database …")
    await init_db()
    logger.info("Database ready.")

    yield
    # ── Shutdown (nothing to release for SQLite / in-memory dict) ────────────


app = FastAPI(
    title="FreightSense",
    description="AI-powered shipment delay intervention engine — deterministic risk scoring + LLM reasoning + human-override audit.",
    version="0.1.0",
    lifespan=lifespan,
)

# API routes
app.include_router(router, prefix="/api")

# Static UI — served from app/static/
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    """Redirect browser root to the single-page UI."""
    return RedirectResponse(url="/static/index.html")


@app.get("/health", tags=["ops"])
async def health() -> dict:
    """Cloud Run / load-balancer health check endpoint."""
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)

