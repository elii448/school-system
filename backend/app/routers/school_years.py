"""``/api/v1/school-years`` — the annual period everything else is scoped to.

Reads are capability-gated with ``config:read``, which all three staff roles
hold; writes are administrator-only. Both guards come from
``app.dependencies``, which is what the RBAC sweep asserts of every protected
route.

``GET /active`` is declared **before** ``GET /{school_year_id}``: FastAPI matches
in declaration order, and an integer path parameter would otherwise consume the
literal ``active`` and answer 422 instead of the contract's 404
``no_active_year``. ``POST /{id}/activate`` is the only way to change the active
year — there is deliberately no deactivate route, and PATCH cannot touch
``is_active``.

``school_year_id`` is bounded to SQLite's signed 64-bit INTEGER on both ends:
a value past either end is a 422 body failure instead of an ``OverflowError``
and a plain-text 500, while small values such as ``0`` or ``-1`` are simply
missing rows (404).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from app.dependencies import DbSession, require_capability, require_role
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.school_year import (
    SQLITE_INT_MAX,
    SchoolYearCreateRequest,
    SchoolYearSummary,
    SchoolYearUpdateRequest,
)
from app.services import school_year_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

ConfigReader = Annotated[User, Depends(require_capability("config:read"))]
AdminUser = Annotated[User, Depends(require_role("administrator"))]

SchoolYearId = Annotated[int, Path(ge=-(2**63), le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[SchoolYearSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_school_years(
    db: DbSession,
    actor: ConfigReader,
    params: Annotated[PageParams, Depends(page_params)],
    include_inactive: bool = False,
) -> Page[SchoolYearSummary]:
    """List years newest-first, hiding the inactive ones unless asked."""
    page = await school_year_service.list_school_years(
        db, include_inactive=include_inactive, page=params
    )
    return Page[SchoolYearSummary](
        items=[SchoolYearSummary.model_validate(year) for year in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


# Declared before "/{school_year_id}" on purpose: see the module docstring.
@router.get(
    "/active",
    response_model=SchoolYearSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM},
)
async def get_active_school_year(db: DbSession, actor: ConfigReader) -> SchoolYearSummary:
    """The single active year, or 404 ``no_active_year``."""
    year = await school_year_service.get_active_school_year(db)
    return SchoolYearSummary.model_validate(year)


@router.get(
    "/{school_year_id}",
    response_model=SchoolYearSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_school_year(
    school_year_id: SchoolYearId, db: DbSession, actor: ConfigReader
) -> SchoolYearSummary:
    """Read one school year, active or not."""
    year = await school_year_service.get_school_year(db, school_year_id)
    return SchoolYearSummary.model_validate(year)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SchoolYearSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_school_year(
    payload: SchoolYearCreateRequest, db: DbSession, actor: AdminUser
) -> SchoolYearSummary:
    """Create an inactive year; a duplicate name or overlapping range is a 409."""
    year = await school_year_service.create_school_year(
        db,
        actor=actor,
        name=payload.name,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    return SchoolYearSummary.model_validate(year)


@router.patch(
    "/{school_year_id}",
    response_model=SchoolYearSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_school_year(
    school_year_id: SchoolYearId,
    payload: SchoolYearUpdateRequest,
    db: DbSession,
    actor: AdminUser,
) -> SchoolYearSummary:
    """Rename a year or move its range; ``is_active`` is not a body field."""
    changes = payload.model_dump(exclude_unset=True)
    expected_updated_at = changes.pop("expected_updated_at", None)
    year = await school_year_service.update_school_year(
        db,
        actor=actor,
        school_year_id=school_year_id,
        changes=changes,
        expected_updated_at=expected_updated_at,
    )
    return SchoolYearSummary.model_validate(year)


@router.post(
    "/{school_year_id}/activate",
    response_model=SchoolYearSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def activate_school_year(
    school_year_id: SchoolYearId, db: DbSession, actor: AdminUser
) -> SchoolYearSummary:
    """Make one year the only active one; activating the active year is a no-op."""
    year = await school_year_service.activate_school_year(
        db, actor=actor, school_year_id=school_year_id
    )
    return SchoolYearSummary.model_validate(year)
