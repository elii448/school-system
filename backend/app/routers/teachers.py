"""``/api/v1/teachers`` — teacher master data.

Reads are capability-gated with ``config:read``, which all three staff roles hold;
writes are administrator-only. Both guards come from ``app.dependencies``, which
is what the wave-1 RBAC sweep asserts of every protected route.

The router stays thin: it parses, gates and serialises. The service owns the rules
and the transaction boundary.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.dependencies import DbSession, require_capability, require_role
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.teacher import (
    SQLITE_INT_MAX,
    TeacherCreateRequest,
    TeacherSummary,
    TeacherUpdateRequest,
)
from app.services import teacher_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

ConfigReader = Annotated[User, Depends(require_capability("config:read"))]
AdminUser = Annotated[User, Depends(require_role("administrator"))]

# Upper bound only: ``/teachers/0`` is a 404, ``/teachers/2**63`` is a 422, never a 500.
TeacherId = Annotated[int, Path(le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[TeacherSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_teachers(
    db: DbSession,
    actor: ConfigReader,
    params: Annotated[PageParams, Depends(page_params)],
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_inactive: bool = False,
) -> Page[TeacherSummary]:
    """List teachers ordered by name, active only unless asked otherwise."""
    page = await teacher_service.list_teachers(
        db, q=q, include_inactive=include_inactive, page=params
    )
    return Page[TeacherSummary](
        items=[TeacherSummary.model_validate(teacher) for teacher in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{teacher_id}",
    response_model=TeacherSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_teacher(teacher_id: TeacherId, db: DbSession, actor: ConfigReader) -> TeacherSummary:
    """Read one teacher, active or not."""
    teacher = await teacher_service.get_teacher(db, teacher_id)
    return TeacherSummary.model_validate(teacher)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TeacherSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_teacher(
    payload: TeacherCreateRequest, db: DbSession, actor: AdminUser
) -> TeacherSummary:
    """Create a teacher; a duplicate employee number is a 409."""
    teacher = await teacher_service.create_teacher(
        db,
        actor=actor,
        employee_no=payload.employee_no,
        first_name=payload.first_name,
        last_name=payload.last_name,
        middle_name=payload.middle_name,
    )
    return TeacherSummary.model_validate(teacher)


@router.patch(
    "/{teacher_id}",
    response_model=TeacherSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_teacher(
    teacher_id: TeacherId, payload: TeacherUpdateRequest, db: DbSession, actor: AdminUser
) -> TeacherSummary:
    """Rename, re-number, clear a middle name or deactivate one teacher."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    teacher = await teacher_service.update_teacher(
        db,
        actor=actor,
        teacher_id=teacher_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )
    return TeacherSummary.model_validate(teacher)
