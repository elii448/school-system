"""``/api/v1/levels`` — level master data.

Reads are capability-gated with ``config:read``, which all three staff roles hold;
writes are administrator-only. Both guards come from ``app.dependencies``, which
is what the wave-1 RBAC sweep asserts of every protected route.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.dependencies import DbSession, require_capability, require_role
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.level import LevelCreateRequest, LevelSummary, LevelUpdateRequest
from app.services import level_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

ConfigReader = Annotated[User, Depends(require_capability("config:read"))]
AdminUser = Annotated[User, Depends(require_role("administrator"))]


@router.get(
    "",
    response_model=Page[LevelSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_levels(
    db: DbSession,
    actor: ConfigReader,
    params: Annotated[PageParams, Depends(page_params)],
    include_inactive: bool = False,
) -> Page[LevelSummary]:
    """List levels in progression order, active only unless asked otherwise."""
    page = await level_service.list_levels(db, include_inactive=include_inactive, page=params)
    return Page[LevelSummary](
        items=[LevelSummary.model_validate(level) for level in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{level_id}",
    response_model=LevelSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_level(level_id: int, db: DbSession, actor: ConfigReader) -> LevelSummary:
    """Read one level, active or not."""
    level = await level_service.get_level(db, level_id)
    return LevelSummary.model_validate(level)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=LevelSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_level(
    payload: LevelCreateRequest, db: DbSession, actor: AdminUser
) -> LevelSummary:
    """Create a level; a duplicate name, code or ordinal is a 409."""
    level = await level_service.create_level(
        db,
        actor=actor,
        name=payload.name,
        code=payload.code,
        stage=payload.stage,
        ordinal=payload.ordinal,
        passing_grade=payload.passing_grade,
    )
    return LevelSummary.model_validate(level)


@router.patch(
    "/{level_id}",
    response_model=LevelSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_level(
    level_id: int, payload: LevelUpdateRequest, db: DbSession, actor: AdminUser
) -> LevelSummary:
    """Rename, re-stage, re-order, re-grade or deactivate one level."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    level = await level_service.update_level(
        db,
        actor=actor,
        level_id=level_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )
    return LevelSummary.model_validate(level)
