"""``/api/v1/students`` — the single student record later features point at.

Reads are capability-gated with ``students:read`` (all three staff roles hold
it); writes need ``students:write``, which the capability matrix gives to the
registrar only. The administrator is read-only here in the MVP, and there is no
student login — no endpoint creates a ``users`` row.

There is deliberately no DELETE route: ``PATCH {"is_active": false}`` is the soft
delete, because enrollment, grade and ledger history all point at this row and
must keep resolving after a student leaves.

``GET /students`` is the search the registrar uses on enrollment day: ``q`` is a
``student_no`` prefix or a case-insensitive name substring, the result is always
``(last_name, first_name, id)`` and the list hides inactive students unless
``?is_active=false`` asks for them. The list returns ``StudentSummary`` (no
guardian contact); ``GET /{id}`` and both writes return ``StudentDetail``.

``student_id`` is bounded to SQLite's signed 64-bit INTEGER on both ends: a value
past either end is a 422 body failure instead of an ``OverflowError`` and a
plain-text 500, while small values such as ``0`` or ``-1`` are simply missing
rows (404).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.student import (
    SQLITE_INT_MAX,
    StudentCreateRequest,
    StudentDetail,
    StudentSummary,
    StudentUpdateRequest,
)
from app.services import student_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

StudentReader = Annotated[User, Depends(require_capability("students:read"))]
StudentWriter = Annotated[User, Depends(require_capability("students:write"))]

StudentId = Annotated[int, Path(ge=-(2**63), le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[StudentSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_students(
    db: DbSession,
    actor: StudentReader,
    params: Annotated[PageParams, Depends(page_params)],
    q: str = "",
    is_active: bool = True,
) -> Page[StudentSummary]:
    """Search students, active ones by default, ordered by name."""
    page = await student_service.list_students(db, q=q, is_active=is_active, page=params)
    return Page[StudentSummary](
        items=[StudentSummary.model_validate(student) for student in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{student_id}",
    response_model=StudentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_student(student_id: StudentId, db: DbSession, actor: StudentReader) -> StudentDetail:
    """Read one student, active or not."""
    student = await student_service.get_student(db, student_id)
    return StudentDetail.model_validate(student)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=StudentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_student(
    payload: StudentCreateRequest, db: DbSession, actor: StudentWriter
) -> StudentDetail:
    """Create a student; a taken number or a probable duplicate is a 409."""
    student = await student_service.create_student(db, actor=actor, data=payload)
    return StudentDetail.model_validate(student)


@router.patch(
    "/{student_id}",
    response_model=StudentDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_student(
    student_id: StudentId,
    payload: StudentUpdateRequest,
    db: DbSession,
    actor: StudentWriter,
) -> StudentDetail:
    """Update a student or deactivate it; ``is_active`` is the soft delete."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    student = await student_service.update_student(
        db,
        actor=actor,
        student_id=student_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )
    return StudentDetail.model_validate(student)
