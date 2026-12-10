"""``/api/v1/subjects`` — the global subject catalogue.

Reads are capability-gated with ``config:read``, which all three staff roles
hold; writes are administrator-only. Both guards come from
``app.dependencies``, which is what the wave-1 RBAC sweep asserts of every
protected route.

``subject_id`` carries an upper bound only: a value past SQLite's 64-bit INTEGER
is a 422 body failure instead of a 500, while ``0`` is simply a missing row (404).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.dependencies import DbSession, require_capability, require_role
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.subject import (
    SQLITE_INT_MAX,
    SubjectCreateRequest,
    SubjectSummary,
    SubjectUpdateRequest,
)
from app.services import subject_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

ConfigReader = Annotated[User, Depends(require_capability("config:read"))]
AdminUser = Annotated[User, Depends(require_role("administrator"))]

SubjectId = Annotated[int, Path(le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[SubjectSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_subjects(
    db: DbSession,
    actor: ConfigReader,
    params: Annotated[PageParams, Depends(page_params)],
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_inactive: bool = False,
) -> Page[SubjectSummary]:
    """List subjects by code, optionally filtered by text and active state."""
    page = await subject_service.list_subjects(
        db, q=q, include_inactive=include_inactive, page=params
    )
    return Page[SubjectSummary](
        items=[SubjectSummary.model_validate(subject) for subject in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{subject_id}",
    response_model=SubjectSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_subject(subject_id: SubjectId, db: DbSession, actor: ConfigReader) -> SubjectSummary:
    """Read one subject, active or not."""
    subject = await subject_service.get_subject(db, subject_id)
    return SubjectSummary.model_validate(subject)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SubjectSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_subject(
    payload: SubjectCreateRequest, db: DbSession, actor: AdminUser
) -> SubjectSummary:
    """Create a subject; a duplicate code (case-insensitively) is a 409."""
    subject = await subject_service.create_subject(
        db,
        actor=actor,
        code=payload.code,
        name=payload.name,
        description=payload.description,
    )
    return SubjectSummary.model_validate(subject)


@router.patch(
    "/{subject_id}",
    response_model=SubjectSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_subject(
    subject_id: SubjectId,
    payload: SubjectUpdateRequest,
    db: DbSession,
    actor: AdminUser,
) -> SubjectSummary:
    """Rename, re-describe, recode or (de)activate one subject."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    subject = await subject_service.update_subject(
        db,
        actor=actor,
        subject_id=subject_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )
    return SubjectSummary.model_validate(subject)
