"""``/api/v1/fee-schedules`` — itemised price lists per school year and level.

Reads are capability-gated with ``config:read`` (all three staff roles); writes are
``config:write`` (administrator only). Both guards come from
``app.dependencies``, which is what the wave-1 RBAC sweep asserts of every
protected route.

Path and filter ids are bounded by ``SQLITE_INT_MAX``: Pydantic accepts unbounded
ints, but SQLite rejects anything past 64 bits with ``OverflowError``, which would
surface as a 500 instead of the contract's 422.

``DELETE`` on the collection's ``/{id}`` is deliberately **not** offered — a
wrong price is corrected by editing the items — so that request is a 405.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, status

from app.dependencies import DbSession, require_capability
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.fee_schedule import (
    SQLITE_INT_MAX,
    FeeScheduleCreateRequest,
    FeeScheduleDetail,
    FeeScheduleItem,
    FeeScheduleItemCreateRequest,
    FeeScheduleItemUpdateRequest,
    FeeScheduleSummary,
    FeeScheduleUpdateRequest,
)
from app.services import fee_schedule_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

ConfigReader = Annotated[User, Depends(require_capability("config:read"))]
ConfigWriter = Annotated[User, Depends(require_capability("config:write"))]

FeeScheduleId = Annotated[int, Path(ge=1, le=SQLITE_INT_MAX)]
FilterId = Annotated[int | None, Query(ge=1, le=SQLITE_INT_MAX)]


@router.get(
    "",
    response_model=Page[FeeScheduleSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_fee_schedules(
    db: DbSession,
    actor: ConfigReader,
    params: Annotated[PageParams, Depends(page_params)],
    school_year_id: FilterId = None,
    level_id: FilterId = None,
) -> Page[FeeScheduleSummary]:
    """List schedules, filtered by year and/or level, with recomputed totals."""
    return await fee_schedule_service.list_fee_schedules(
        db,
        school_year_id=school_year_id,
        level_id=level_id,
        page=params,
    )


@router.get(
    "/{fee_schedule_id}",
    response_model=FeeScheduleDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def get_fee_schedule(
    fee_schedule_id: FeeScheduleId, db: DbSession, actor: ConfigReader
) -> FeeScheduleDetail:
    """Read one schedule with its items, notes and totals."""
    return await fee_schedule_service.get_fee_schedule_detail(db, fee_schedule_id)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=FeeScheduleSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_fee_schedule(
    payload: FeeScheduleCreateRequest, db: DbSession, actor: ConfigWriter
) -> FeeScheduleSummary:
    """Create the header for a year+level pair; a second one is a 409."""
    return await fee_schedule_service.create_fee_schedule(
        db,
        actor=actor,
        school_year_id=payload.school_year_id,
        level_id=payload.level_id,
    )


@router.patch(
    "/{fee_schedule_id}",
    response_model=FeeScheduleDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def update_fee_schedule(
    fee_schedule_id: FeeScheduleId,
    payload: FeeScheduleUpdateRequest,
    db: DbSession,
    actor: ConfigWriter,
) -> FeeScheduleDetail:
    """Replace the header notes; an omitted ``notes`` changes nothing."""
    changes = payload.model_dump(exclude_unset=True)
    if "notes" not in changes:
        return await fee_schedule_service.get_fee_schedule_detail(db, fee_schedule_id)
    return await fee_schedule_service.update_fee_schedule(
        db,
        actor=actor,
        fee_schedule_id=fee_schedule_id,
        notes=changes["notes"],
    )


@router.post(
    "/{fee_schedule_id}/items",
    status_code=status.HTTP_201_CREATED,
    response_model=FeeScheduleItem,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def add_fee_schedule_item(
    fee_schedule_id: FeeScheduleId,
    payload: FeeScheduleItemCreateRequest,
    db: DbSession,
    actor: ConfigWriter,
) -> FeeScheduleItem:
    """Append one priced line to a schedule."""
    item = await fee_schedule_service.add_item(
        db,
        actor=actor,
        fee_schedule_id=fee_schedule_id,
        category=payload.category,
        description=payload.description,
        amount_minor=payload.amount_minor,
        sort_order=payload.sort_order,
    )
    return FeeScheduleItem.model_validate(item)


@router.patch(
    "/{fee_schedule_id}/items/{item_id}",
    response_model=FeeScheduleItem,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 422: _PROBLEM},
)
async def update_fee_schedule_item(
    fee_schedule_id: FeeScheduleId,
    item_id: FeeScheduleId,
    payload: FeeScheduleItemUpdateRequest,
    db: DbSession,
    actor: ConfigWriter,
) -> FeeScheduleItem:
    """Patch one line; the schedule's totals follow on the next read."""
    changes = payload.model_dump(exclude_unset=True)
    item = await fee_schedule_service.update_item(
        db,
        actor=actor,
        fee_schedule_id=fee_schedule_id,
        item_id=item_id,
        changes=changes,
    )
    return FeeScheduleItem.model_validate(item)


@router.delete(
    "/{fee_schedule_id}/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def delete_fee_schedule_item(
    fee_schedule_id: FeeScheduleId,
    item_id: FeeScheduleId,
    db: DbSession,
    actor: ConfigWriter,
) -> None:
    """Remove one line; 409 ``item_in_use`` once a ledger entry references it."""
    await fee_schedule_service.delete_item(
        db, actor=actor, fee_schedule_id=fee_schedule_id, item_id=item_id
    )


@router.post(
    "/{fee_schedule_id}/copy-from/{source_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=FeeScheduleDetail,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def copy_fee_schedule_items(
    fee_schedule_id: FeeScheduleId,
    source_id: FeeScheduleId,
    db: DbSession,
    actor: ConfigWriter,
    mode: Annotated[Literal["replace"] | None, Query()] = None,
) -> FeeScheduleDetail:
    """Copy every item from another schedule onto this one."""
    return await fee_schedule_service.copy_items(
        db,
        actor=actor,
        target_id=fee_schedule_id,
        source_id=source_id,
        mode=mode,
    )
