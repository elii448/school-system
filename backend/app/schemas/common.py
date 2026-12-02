"""Shared request/response contracts used by every feature router."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from fastapi import Depends, Header
from pydantic import BaseModel, ConfigDict

from app.errors import BadRequest
from app.pagination import Page, PageParams

__all__ = [
    "IdempotencyKey",
    "IDEMPOTENCY_HEADER",
    "ORMBase",
    "Page",
    "PageParams",
    "Role",
    "ExpectedUpdatedAt",
    "idempotency_key",
]

IDEMPOTENCY_HEADER = "Idempotency-Key"

Role = Literal["administrator", "registrar", "accounting"]


class ORMBase(BaseModel):
    """Base for response models built from ORM rows.

    Response models list their fields explicitly, which is what keeps
    ``password_hash`` out of every payload.
    """

    model_config = ConfigDict(from_attributes=True)


class ExpectedUpdatedAt(BaseModel):
    """Optimistic-concurrency field accepted by every mutating payload."""

    expected_updated_at: dt.datetime | None = None


def idempotency_key(
    key: Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)] = None,
) -> str:
    """Required on ledger posting; absent means a malformed request (400)."""
    if not key or not key.strip():
        raise BadRequest(
            f"{IDEMPOTENCY_HEADER} header is required for this endpoint",
            code="idempotency_key_required",
        )
    return key


IdempotencyKey = Annotated[str, Depends(idempotency_key)]
