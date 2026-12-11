"""``/api/v1/grades`` — the gradebook the registrar writes and staff read.

Reads are capability-gated with ``grades:read`` (administrator and registrar);
the batch write needs ``grades:write``, which only the registrar holds — an
administrator can inspect grades but not alter them, and accounting has neither
capability, so both calls are 403 for it. The guards come from
``app.dependencies``, which is what the wave-1 RBAC sweep asserts of every
protected route.

``PUT`` is declared under its own literal segment (``/enrollments/{id}``) rather
than at the router root, so it can never shadow the two ``GET`` routes. Integer
parameters are bounded on **both** ends of SQLite's signed 64-bit range: a value
outside it is a 422 instead of an ``OverflowError`` 500, while a value inside it
that simply does not exist is a 404.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.grade import (
    SQLITE_INT_MAX,
    GradeBatchRequest,
    GradeBatchResult,
    GradeOut,
)
from app.services import grade_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

GradeReader = Annotated[User, Depends(require_capability("grades:read"))]
GradeWriter = Annotated[User, Depends(require_capability("grades:write"))]

_ID_MIN = -(2**63)

EnrollmentId = Annotated[int, Path(ge=_ID_MIN, le=SQLITE_INT_MAX)]
StudentId = Annotated[int, Path(ge=_ID_MIN, le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[GradeOut],
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def list_grades(
    db: DbSession,
    actor: GradeReader,
    params: Annotated[PageParams, Depends(page_params)],
    enrollment_id: Annotated[int, Query(ge=_ID_MIN, le=SQLITE_INT_MAX)],
) -> Page[GradeOut]:
    """Every grade recorded against one enrollment."""
    return await grade_service.list_grades(db, enrollment_id=enrollment_id, page=params)


@router.get(
    "/students/{student_id}",
    response_model=Page[GradeOut],
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def list_student_grades(
    student_id: StudentId,
    db: DbSession,
    actor: GradeReader,
    params: Annotated[PageParams, Depends(page_params)],
    school_year_id: Annotated[int | None, Query(ge=_ID_MIN, le=SQLITE_INT_MAX)] = None,
) -> Page[GradeOut]:
    """Every grade of one student, across years unless ``school_year_id`` names one."""
    return await grade_service.list_student_grades(
        db, student_id=student_id, school_year_id=school_year_id, page=params
    )


@router.put(
    "/enrollments/{enrollment_id}",
    response_model=GradeBatchResult,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def put_enrollment_grades(
    enrollment_id: EnrollmentId,
    payload: GradeBatchRequest,
    db: DbSession,
    actor: GradeWriter,
) -> GradeBatchResult:
    """Idempotently upsert a batch of grades for one enrollment."""
    return await grade_service.put_enrollment_grades(
        db, actor=actor, enrollment_id=enrollment_id, entries=payload.entries
    )
