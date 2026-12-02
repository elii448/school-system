"""``GET /health`` — the only unauthenticated endpoint.

Served twice by ``main.py``: at ``/health`` and at ``/api/v1/health``.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings
from app.database import utcnow

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    version: str
    time: str


@router.get("/health", response_model=HealthResponse, tags=["health"])
async def health() -> HealthResponse:
    """Liveness probe: no session, no database access, no auth."""
    return HealthResponse(
        status="ok",
        version=settings.app_version,
        time=utcnow().isoformat(),
    )
