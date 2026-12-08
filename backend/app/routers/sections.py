"""``/api/v1/sections`` — per-year, per-level class sections.

Reads are capability-gated with ``config:read`` (all three staff roles); writes are
administrator-only. Both guards come from ``app.dependencies``, which is what the
wave-1 RBAC sweep asserts of every protected route.

``school_year_id`` is a plain integer here: F06 owns ``school_years`` and ships in
the same wave. A dangling ``level_id`` is a 422 body failure, handled by the
service.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.dependencies import DbSession, require_capability, require_role
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.section import SectionCreateRequest, SectionSummary, SectionUpdateRequest
from app.services import section_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

ConfigReader = Annotated[User, Depends(require_capability("config:read"))]
AdminUser = Annotated[User, Depends(require_role("administrator"))]


@router.get(
    "",
    response_model=Page[SectionSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_sections(
    db: DbSession,
    actor: ConfigReader,
    params: Annotated[PageParams, Depends(page_params)],
    school_year_id: int | None = None,
    level_id: int | None = None,
    include_inactive: bool = False,
) -> Page[SectionSummary]:
    """List sections, filterable by year and by year+level."""
    page = await section_service.list_sections(
        db,
        school_year_id=school_year_id,
        level_id=level_id,
        include_inactive=include_inactive,
        page=params,
    )
    return Page[SectionSummary](
        items=[SectionSummary.model_validate(section) for section in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{section_id}",
    response_model=SectionSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_section(section_id: int, db: DbSession, actor: ConfigReader) -> SectionSummary:
    """Read one section, active or not."""
    section = await section_service.get_section(db, section_id)
    return SectionSummary.model_validate(section)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SectionSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_section(
    payload: SectionCreateRequest, db: DbSession, actor: AdminUser
) -> SectionSummary:
    """Create a section; a duplicate name in the same year+level is a 409."""
    section = await section_service.create_section(
        db,
        actor=actor,
        school_year_id=payload.school_year_id,
        level_id=payload.level_id,
        name=payload.name,
        capacity=payload.capacity,
    )
    return SectionSummary.model_validate(section)


@router.patch(
    "/{section_id}",
    response_model=SectionSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_section(
    section_id: int, payload: SectionUpdateRequest, db: DbSession, actor: AdminUser
) -> SectionSummary:
    """Rename, re-scope, re-cap or deactivate one section."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    section = await section_service.update_section(
        db,
        actor=actor,
        section_id=section_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )
    return SectionSummary.model_validate(section)
