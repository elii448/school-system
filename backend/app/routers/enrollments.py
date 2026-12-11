"""``/api/v1/enrollments`` — the registrar's placement of a student in a year.

Reads are capability-gated with ``enrollment:read`` (all three staff roles) and
writes with ``enrollment:write`` (registrar only), both from
``app.dependencies``, which is what the wave-1 RBAC sweep asserts of every
protected route.

``GET /suggested-placement`` is declared **before** ``GET /{enrollment_id}`` on
purpose: Starlette matches in declaration order, and an ``int`` path parameter
declared first would consume the literal segment and answer 422 instead of the
suggestion.

Every integer that arrives in a path or a query string is bounded by
``SQLITE_INT_MAX``, matching the sibling routers. Pydantic accepts unbounded
Python ints, but SQLite rejects anything past 64 bits with an ``OverflowError``
that would surface as a plain-text 500 instead of the contract's 422.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.enrollment import (
    SQLITE_INT_MAX,
    EnrollmentCreateRequest,
    EnrollmentDetail,
    EnrollmentStatus,
    EnrollmentStatusRequest,
    EnrollmentSummary,
    EnrollmentUpdateRequest,
    SuggestedPlacement,
)
from app.services import enrollment_charge_service, enrollment_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

EnrollmentReader = Annotated[User, Depends(require_capability("enrollment:read"))]
EnrollmentWriter = Annotated[User, Depends(require_capability("enrollment:write"))]

# SQLite's INTEGER is signed 64-bit; a larger bind raises OverflowError.
EnrollmentId = Annotated[int, Path(ge=-(2**63), le=SQLITE_INT_MAX)]
QueryId = Annotated[int, Query(ge=-(2**63), le=SQLITE_INT_MAX)]
FilterId = Annotated[int | None, Query(ge=-(2**63), le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[EnrollmentSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_enrollments(
    db: DbSession,
    actor: EnrollmentReader,
    params: Annotated[PageParams, Depends(page_params)],
    student_id: FilterId = None,
    school_year_id: FilterId = None,
    level_id: FilterId = None,
    section_id: FilterId = None,
    status: EnrollmentStatus | None = None,
    unbilled: bool | None = None,
) -> Page[EnrollmentSummary]:
    """One page of enrollments, filterable by student, year, level, section and status.

    ``?unbilled=true`` keeps only the enrollments with no effective charge — the
    accounting worklist F12 exists to make visible.
    """
    return await enrollment_service.list_enrollments(
        db,
        student_id=student_id,
        school_year_id=school_year_id,
        level_id=level_id,
        section_id=section_id,
        status=status,
        unbilled=unbilled,
        page=params,
    )


@router.get(
    "/suggested-placement",
    response_model=SuggestedPlacement,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def suggested_placement(
    student_id: QueryId,
    school_year_id: QueryId,
    db: DbSession,
    actor: EnrollmentReader,
) -> SuggestedPlacement:
    """The previous year's level/section, or ``no_history`` for a first-year student."""
    return await enrollment_service.suggest_placement(
        db, student_id=student_id, school_year_id=school_year_id
    )


@router.get(
    "/{enrollment_id}",
    response_model=EnrollmentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_enrollment(
    enrollment_id: EnrollmentId, db: DbSession, actor: EnrollmentReader
) -> EnrollmentDetail:
    """Read one enrollment, whatever its status."""
    return await enrollment_service.get_enrollment(db, enrollment_id)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=EnrollmentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_enrollment(
    payload: EnrollmentCreateRequest, db: DbSession, actor: EnrollmentWriter
) -> EnrollmentDetail:
    """Create the one active enrollment, then post its tuition charges.

    The charge is posted **after** the enrollment commits (``A11-F12``): a ledger
    failure leaves a real enrollment that is ``unbilled`` and retryable, rather
    than a registrar who cannot enroll anybody.
    """
    detail = await enrollment_service.create_enrollment(
        db,
        actor=actor,
        student_id=payload.student_id,
        school_year_id=payload.school_year_id,
        level_id=payload.level_id,
        section_id=payload.section_id,
        enrollment_date=payload.enrollment_date,
        notes=payload.notes,
        # F14: the only way the body's graduated override reaches the guard.
        allow_graduated=payload.allow_graduated,
    )
    result = await enrollment_charge_service.post_enrollment_charges(db, detail, actor)
    return enrollment_charge_service.apply_result(detail, result)


@router.patch(
    "/{enrollment_id}",
    response_model=EnrollmentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_enrollment(
    enrollment_id: EnrollmentId,
    payload: EnrollmentUpdateRequest,
    db: DbSession,
    actor: EnrollmentWriter,
) -> EnrollmentDetail:
    """Change the level and/or section; a stale token is a 409."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    return await enrollment_service.update_placement(
        db,
        actor=actor,
        enrollment_id=enrollment_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )


@router.post(
    "/{enrollment_id}/status",
    response_model=EnrollmentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def change_enrollment_status(
    enrollment_id: EnrollmentId,
    payload: EnrollmentStatusRequest,
    db: DbSession,
    actor: EnrollmentWriter,
) -> EnrollmentDetail:
    """Move the enrollment along its state machine, recording the reason in notes.

    A transition **to** ``enrolled`` (the ``dropped -> enrolled`` re-activation)
    re-runs the posting with the same deterministic keys, so nothing duplicates.
    """
    detail = await enrollment_service.change_status(
        db,
        actor=actor,
        enrollment_id=enrollment_id,
        status=payload.status,
        reason=payload.reason,
    )
    if payload.status != "enrolled":
        return detail
    result = await enrollment_charge_service.post_enrollment_charges(db, detail, actor)
    return enrollment_charge_service.apply_result(detail, result)
