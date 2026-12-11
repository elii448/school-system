"""``/api/v1/status-events`` — the registrar's manual progression decisions.

Reads are capability-gated with ``grades:read`` (administrator and registrar) and
the write with ``grades:write`` (registrar only), the same pair F13 uses. The
contract reuses those capabilities rather than adding a ``progression:*`` pair
because ``permissions.py`` is a shared F01 file: a new capability there would need
the wave integrator, and "who may record a decision" is exactly the PRD's open
question — the capability boundary is not the place to guess it.

The write is a ``POST`` and there is deliberately no ``PATCH``/``DELETE``: the
table is append-only, so a wrong decision is corrected by a decision for a later
year, never by editing history.

Every integer that arrives in a path or a query string is bounded by both ends of
SQLite's signed 64-bit range, matching the sibling routers: a value outside it is a
422 instead of an ``OverflowError`` 500, while a value inside it that simply does
not exist is a 404 (or the contract's own empty page for a filter id).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.status_event import (
    SQLITE_INT_MAX,
    Decision,
    StatusEventCreateRequest,
    StatusEventOut,
)
from app.services import progression_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

EventReader = Annotated[User, Depends(require_capability("grades:read"))]
EventWriter = Annotated[User, Depends(require_capability("grades:write"))]

_ID_MIN = -(2**63)

StudentId = Annotated[int, Path(ge=_ID_MIN, le=SQLITE_INT_MAX)]
FilterId = Annotated[int | None, Query(ge=_ID_MIN, le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[StatusEventOut],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_status_events(
    db: DbSession,
    actor: EventReader,
    params: Annotated[PageParams, Depends(page_params)],
    student_id: FilterId = None,
    school_year_id: FilterId = None,
    decision: Decision | None = None,
) -> Page[StatusEventOut]:
    """One page of decisions, ordered by ``id``.

    An unknown filter id is an empty page, the way every sibling list endpoint
    treats an unknown filter.
    """
    return await progression_service.list_status_events(
        db,
        student_id=student_id,
        school_year_id=school_year_id,
        decision=decision,
        page=params,
    )


@router.get(
    "/students/{student_id}/history",
    response_model=Page[StatusEventOut],
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def student_history(
    student_id: StudentId,
    db: DbSession,
    actor: EventReader,
    params: Annotated[PageParams, Depends(page_params)],
) -> Page[StatusEventOut]:
    """One student's decisions in school-year order, oldest first."""
    return await progression_service.student_history(db, student_id=student_id, page=params)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=StatusEventOut,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_status_event(
    payload: StatusEventCreateRequest,
    db: DbSession,
    actor: EventWriter,
) -> StatusEventOut:
    """Record one decision and apply its enrollment side effect atomically.

    The event, the enrollment status change and both audit rows share one
    transaction: a decision never exists without the status it describes.
    """
    return await progression_service.create_decision(
        db,
        actor=actor,
        student_id=payload.student_id,
        school_year_id=payload.school_year_id,
        decision=payload.decision,
        effective_date=payload.effective_date,
        notes=payload.notes,
    )
