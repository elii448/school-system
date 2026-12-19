"""``/api/v1/ledger`` — posting, voiding, the journal read and the balance read.

The router carries no business rules; every rule lives in
``app.services.ledger_service``. Two wiring choices matter:

* **Capabilities, not roles.** Writes are gated by ``ledger:write`` (accounting
  only) and reads by ``ledger:read`` (all three staff roles), both from the
  capability matrix ``app.permissions``. The guards come from
  ``app.dependencies``, which is what the wave-1 RBAC sweep asserts of every
  protected route.
* **The student-scoped reads live under ``/ledger``.** The command file's
  "Chosen resolution" fixes them at ``/api/v1/ledger/students/{id}/...`` so that
  F11 needs no edit to another feature's router or to the shared registry.

One router object is enough: F01 already mounts it under ``/ledger``, and the
relative ``/students/...`` paths below become the contract's full paths. The
``Idempotency-Key`` header is required only on the posting route, through the
shared dependency that answers 400 ``idempotency_key_required`` when absent.

Every path and query integer is bounded by ``SQLITE_INT_MAX``: Pydantic accepts
unbounded Python ints, but SQLite rejects anything past 64 bits with an
``OverflowError`` that would surface as a plain-text 500 instead of a 422.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.common import IdempotencyKey
from app.schemas.ledger import (
    SQLITE_INT_MAX,
    BalanceResponse,
    LedgerEntryCreateRequest,
    LedgerEntryResponse,
    LedgerVoidRequest,
)
from app.services import ledger_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

LedgerReader = Annotated[User, Depends(require_capability("ledger:read"))]
LedgerWriter = Annotated[User, Depends(require_capability("ledger:write"))]

EntryId = Annotated[int, Path(gt=0, le=SQLITE_INT_MAX)]
StudentId = Annotated[int, Path(gt=0, le=SQLITE_INT_MAX)]
FilterId = Annotated[int | None, Query(ge=-(2**63), le=SQLITE_INT_MAX)]


@router.post(
    "/entries",
    status_code=status.HTTP_201_CREATED,
    response_model=LedgerEntryResponse,
    responses={
        400: _PROBLEM,
        401: _PROBLEM,
        403: _PROBLEM,
        404: _PROBLEM,
        409: _PROBLEM,
        422: _PROBLEM,
    },
)
async def post_entry(
    payload: LedgerEntryCreateRequest,
    db: DbSession,
    actor: LedgerWriter,
    key: IdempotencyKey,
):
    """Append one charge, payment or adjustment, or replay a stored response."""
    result = await ledger_service.post_entry(db, actor=actor, payload=payload, idempotency_key=key)
    if isinstance(result, ledger_service.Replay):
        # Replayed verbatim: no re-validation, no second entry, no second audit.
        return Response(
            content=result.body,
            status_code=result.status_code,
            media_type="application/json",
        )
    return result


@router.post(
    "/entries/{entry_id}/void",
    status_code=status.HTTP_201_CREATED,
    response_model=LedgerEntryResponse,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def void_entry(
    entry_id: EntryId,
    payload: LedgerVoidRequest,
    db: DbSession,
    actor: LedgerWriter,
) -> LedgerEntryResponse:
    """Post the mirrored reversal for one entry; the original is never edited."""
    return await ledger_service.void_entry(
        db, actor=actor, entry_id=entry_id, reason=payload.reason
    )


@router.get(
    "/students/{student_id}/ledger",
    response_model=Page[LedgerEntryResponse],
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def list_entries(
    student_id: StudentId,
    db: DbSession,
    actor: LedgerReader,
    params: Annotated[PageParams, Depends(page_params)],
    school_year_id: FilterId = None,
    include_voided: bool = False,
) -> Page[LedgerEntryResponse]:
    """One page of the student's journal, effective rows unless ``include_voided``."""
    return await ledger_service.list_entries(
        db,
        student_id=student_id,
        school_year_id=school_year_id,
        include_voided=include_voided,
        page=params,
    )


@router.get(
    "/students/{student_id}/balance",
    response_model=BalanceResponse,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_balance(
    student_id: StudentId,
    db: DbSession,
    actor: LedgerReader,
    school_year_id: FilterId = None,
) -> BalanceResponse:
    """The signed sums over the effective rows; a credit stays negative."""
    return await ledger_service.get_balance(
        db, student_id=student_id, school_year_id=school_year_id
    )
