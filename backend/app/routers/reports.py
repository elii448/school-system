"""``/api/v1/reports`` — read-only summaries and the reconciliation export.

The router carries no aggregation logic; every figure comes from
``app.services.report_service``. Three wiring choices are deliberate:

* **One capability for all four routes.** ``reports:read`` is held by all three
  staff roles (``app.permissions``), which is what "all roles may read" means
  here. There is no write route, so a router-level guard would be redundant with
  the per-route one the RBAC sweep asserts.
* **``?school_year_id=`` is optional on all four.** Omitted, the service resolves
  the active year; a past year is readable by passing its id, which is why the
  reports survive the year turning over.
* **Every integer F15 declares is bounded.** ``?school_year_id=`` is
  ``ge=1, le=SQLITE_INT_MAX`` and ``?reason=`` is length-capped, because Pydantic
  accepts unbounded Python ints and SQLite rejects anything past 64 bits with an
  ``OverflowError`` that would surface as a plain-text 500 instead of a 422.
  ``?page=`` is the exception: it comes from the shared ``page_params``
  dependency, which bounds it below but not above. That gap is pre-existing in
  ``app/pagination.py`` (an integrator-owned file) and is recorded as an open
  question in the S15 session record rather than patched here.

The CSV route is the one endpoint with no ``response_model``: PROTOCOL's
"every endpoint declares one" describes JSON envelopes, and the contract
requires a plain ``Response`` so FastAPI cannot re-serialise the body as JSON.
Its OpenAPI entry declares the media type directly instead.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import PageParams, page_params
from app.schemas.reports import (
    SQLITE_INT_MAX,
    AdjustmentsResponse,
    EnrollmentSummaryResponse,
    LedgerSummaryResponse,
)
from app.services import report_service

router = APIRouter()

_PROBLEM: dict[str, Any] = {"content": {"application/problem+json": {}}}
_NOT_FOUND_ERRORS: dict[int | str, dict[str, Any]] = {
    401: _PROBLEM,
    403: _PROBLEM,
    404: _PROBLEM,
    422: _PROBLEM,
}

ReportsReader = Annotated[User, Depends(require_capability("reports:read"))]
YearId = Annotated[int | None, Query(ge=1, le=SQLITE_INT_MAX)]
ReasonFilter = Annotated[str | None, Query(max_length=20)]


@router.get(
    "/enrollment-summary",
    response_model=EnrollmentSummaryResponse,
    responses=_NOT_FOUND_ERRORS,
)
async def enrollment_summary(
    db: DbSession,
    actor: ReportsReader,
    school_year_id: YearId = None,
) -> EnrollmentSummaryResponse:
    """Counts per level, section and status for one year."""
    year = await report_service.resolve_year(db, school_year_id)
    return await report_service.enrollment_summary(db, year)


@router.get(
    "/ledger-summary",
    response_model=LedgerSummaryResponse,
    responses=_NOT_FOUND_ERRORS,
)
async def ledger_summary(
    db: DbSession,
    actor: ReportsReader,
    params: Annotated[PageParams, Depends(page_params)],
    school_year_id: YearId = None,
) -> LedgerSummaryResponse:
    """Per-student signed totals; ``totals`` describes the year, not the page."""
    year = await report_service.resolve_year(db, school_year_id)
    return await report_service.ledger_summary(db, year, params)


@router.get(
    "/adjustments",
    response_model=AdjustmentsResponse,
    responses=_NOT_FOUND_ERRORS,
)
async def adjustments(
    db: DbSession,
    actor: ReportsReader,
    school_year_id: YearId = None,
    reason: ReasonFilter = None,
) -> AdjustmentsResponse:
    """The manual-correction log: row count and signed total."""
    year = await report_service.resolve_year(db, school_year_id)
    return await report_service.adjustments_report(db, year, reason)


@router.get(
    "/reconciliation.csv",
    response_class=Response,
    responses={
        200: {"content": {"text/csv": {}}, "description": "The whole year as CSV"},
        **_NOT_FOUND_ERRORS,
    },
)
async def reconciliation_csv(
    db: DbSession,
    actor: ReportsReader,
    school_year_id: YearId = None,
) -> Response:
    """The year's ledger per student, formatted for a spreadsheet."""
    year = await report_service.resolve_year(db, school_year_id)
    body = await report_service.reconciliation_csv(db, year)
    return Response(
        content=body.encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="reconciliation-{year.name}.csv"'},
    )
