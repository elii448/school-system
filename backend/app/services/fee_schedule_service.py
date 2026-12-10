"""Fee schedules: the price list, its line items, and copy-forward.

Reads are the interesting half. ``tuition_minor``/``misc_minor``/``lab_minor``/
``other_minor``/``total_minor`` and ``item_count`` are produced by **one**
aggregate query — ``SUM(CASE WHEN category = … THEN amount_minor ELSE 0 END)``
over the ``1:N`` join — so a schedule's totals are always the sum of its current
items and nothing can drift. ``paginate()`` is deliberately not used: it calls
``.scalars()``, which would return only the first column of a multi-column
aggregate row and silently drop every total.

Writes follow the same transaction discipline as the other master-data services:
one commit per mutation with the audit row inside it, and every rule violation
raised as an ``app.errors`` subclass.

Two rules are specific to this feature:

* A dangling ``school_year_id``/``level_id`` is a **body validation failure**
  (422), not a missing resource — 404 means "no schedule with that id".
* ``item_in_use`` tolerates F11's ``ledger_entries`` table being absent, because
  it does not exist yet at S08. It is a guard that starts returning true the day
  F11 ships, without this module changing.
"""

from __future__ import annotations

from typing import Any, NoReturn

from sqlalchemy import case, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app import audit
from app.database import Base, begin_immediate
from app.errors import Conflict, NotFound, ValidationFailed
from app.models.fee_schedule import FeeSchedule, FeeScheduleItem
from app.models.level import Level
from app.models.school_year import SchoolYear
from app.models.user import User
from app.pagination import Page, PageParams
from app.schemas.fee_schedule import (
    SQLITE_INT_MAX,
    FeeScheduleDetail,
    FeeScheduleSummary,
)
from app.schemas.fee_schedule import (
    FeeScheduleItem as FeeScheduleItemSchema,
)

DELETE_MODE = "replace"
ITEM_MUTABLE_FIELDS = frozenset({"category", "description", "amount_minor", "sort_order"})


# ------------------------------------------------------------------ queries ---
def _category_sum(category: str) -> ColumnElement[Any]:
    """``SUM`` of one category's amounts, 0 when there are no items."""
    return func.coalesce(
        func.sum(
            case(
                (FeeScheduleItem.category == category, FeeScheduleItem.amount_minor),
                else_=0,
            )
        ),
        0,
    )


def _summary_select():
    """The header, its joined names and every derived total, in one statement."""
    return (
        select(
            FeeSchedule.id.label("id"),
            FeeSchedule.school_year_id,
            FeeSchedule.level_id,
            FeeSchedule.notes,
            Level.name.label("level_name"),
            SchoolYear.name.label("school_year_name"),
            func.count(FeeScheduleItem.id).label("item_count"),
            _category_sum("tuition").label("tuition_minor"),
            _category_sum("misc").label("misc_minor"),
            _category_sum("lab").label("lab_minor"),
            _category_sum("other").label("other_minor"),
            func.coalesce(func.sum(FeeScheduleItem.amount_minor), 0).label("total_minor"),
            func.count(case((FeeScheduleItem.category == "tuition", FeeScheduleItem.id))).label(
                "tuition_item_count"
            ),
        )
        .select_from(FeeSchedule)
        .join(Level, Level.id == FeeSchedule.level_id)
        .join(SchoolYear, SchoolYear.id == FeeSchedule.school_year_id)
        .outerjoin(FeeScheduleItem, FeeScheduleItem.fee_schedule_id == FeeSchedule.id)
        .group_by(
            FeeSchedule.id,
            FeeSchedule.school_year_id,
            FeeSchedule.level_id,
            FeeSchedule.notes,
            Level.name,
            SchoolYear.name,
        )
    )


def _summary_from_row(row: Any) -> FeeScheduleSummary:
    """Assemble the wire shape, coercing every aggregate to a real Python int."""
    return FeeScheduleSummary(
        id=int(row.id),
        school_year_id=int(row.school_year_id),
        level_id=int(row.level_id),
        level_name=str(row.level_name),
        school_year_name=str(row.school_year_name),
        item_count=int(row.item_count),
        tuition_minor=int(row.tuition_minor),
        misc_minor=int(row.misc_minor),
        lab_minor=int(row.lab_minor),
        other_minor=int(row.other_minor),
        total_minor=int(row.total_minor),
        is_complete=bool(int(row.tuition_item_count)),
    )


def _detail(
    summary: FeeScheduleSummary,
    items: list[FeeScheduleItem],
    notes: str | None,
) -> FeeScheduleDetail:
    return FeeScheduleDetail(
        id=summary.id,
        school_year_id=summary.school_year_id,
        level_id=summary.level_id,
        level_name=summary.level_name,
        school_year_name=summary.school_year_name,
        item_count=summary.item_count,
        tuition_minor=summary.tuition_minor,
        misc_minor=summary.misc_minor,
        lab_minor=summary.lab_minor,
        other_minor=summary.other_minor,
        total_minor=summary.total_minor,
        is_complete=summary.is_complete,
        items=[FeeScheduleItemSchema.model_validate(item) for item in items],
        notes=notes,
    )


# ------------------------------------------------------------------ helpers ---
def _snapshot(schedule: FeeSchedule) -> dict[str, object]:
    return {
        "school_year_id": schedule.school_year_id,
        "level_id": schedule.level_id,
        "notes": schedule.notes,
    }


def _item_snapshot(item: FeeScheduleItem) -> dict[str, object]:
    return {
        "id": item.id,
        "fee_schedule_id": item.fee_schedule_id,
        "category": item.category,
        "description": item.description,
        "amount_minor": item.amount_minor,
        "sort_order": item.sort_order,
    }


def _body_error(field: str, detail: str, code: str) -> ValidationFailed:
    return ValidationFailed(
        detail,
        code=code,
        errors=[{"loc": ["body", field], "message": detail, "type": "value_error"}],
    )


def _level_error(level_id: int) -> ValidationFailed:
    return _body_error("level_id", f"Level {level_id} does not exist", "level_not_found")


def _year_error(school_year_id: int) -> ValidationFailed:
    return _body_error(
        "school_year_id",
        f"School year {school_year_id} does not exist",
        "school_year_not_found",
    )


async def _translate_integrity(
    db: AsyncSession, error: IntegrityError, *, level_id: int, school_year_id: int
) -> NoReturn:
    """Map the constraint the database enforced onto the contract's status codes.

    SQLite's ``FOREIGN KEY constraint failed`` does not name the constraint, and
    this table has two, so the failing parent is re-resolved after the rollback.
    """
    message = str(getattr(error, "orig", error)).upper()
    if "FOREIGN KEY" in message:
        if await db.get(SchoolYear, school_year_id) is None:
            raise _year_error(school_year_id) from None
        raise _level_error(level_id) from None
    if "UNIQUE" in message:
        raise Conflict(
            "A fee schedule already exists for that school year and level",
            code="schedule_exists",
        ) from None
    raise error


async def _ensure_parents_exist(db: AsyncSession, *, school_year_id: int, level_id: int) -> None:
    if await db.get(SchoolYear, school_year_id) is None:
        raise _year_error(school_year_id)
    if await db.get(Level, level_id) is None:
        raise _level_error(level_id)


async def _get_schedule_or_404(
    db: AsyncSession, fee_schedule_id: int, *, code: str = "fee_schedule_not_found"
) -> FeeSchedule:
    schedule = await db.get(FeeSchedule, fee_schedule_id)
    if schedule is None:
        raise NotFound(f"Fee schedule {fee_schedule_id} does not exist", code=code)
    return schedule


async def _get_item_or_404(
    db: AsyncSession, *, fee_schedule_id: int, item_id: int
) -> FeeScheduleItem:
    statement = select(FeeScheduleItem).where(
        FeeScheduleItem.id == item_id,
        FeeScheduleItem.fee_schedule_id == fee_schedule_id,
    )
    item = (await db.execute(statement)).scalar_one_or_none()
    if item is None:
        raise NotFound(
            f"Fee schedule item {item_id} does not exist on schedule {fee_schedule_id}",
            code="fee_schedule_item_not_found",
        )
    return item


async def _next_sort_order(db: AsyncSession, fee_schedule_id: int) -> int:
    highest = (
        await db.execute(
            select(func.max(FeeScheduleItem.sort_order)).where(
                FeeScheduleItem.fee_schedule_id == fee_schedule_id
            )
        )
    ).scalar_one_or_none()
    if highest is None:
        return 0
    following = int(highest) + 1
    if following > SQLITE_INT_MAX - 1:
        raise ValidationFailed(
            "This schedule has no room left for another default sort order; "
            "supply an explicit sort_order",
            code="sort_order_exhausted",
        )
    return following


async def item_in_use(db: AsyncSession, item_id: int) -> bool:
    """True when a ledger row references this fee item.

    F11 owns ``ledger_entries`` and it does not exist at S08, so the guard answers
    "not in use" rather than failing. The table *and* the referencing column are
    both checked, because the column name is F11's contract, not this one's.
    """
    table = Base.metadata.tables.get("ledger_entries")
    if table is None:
        return False
    column = table.c.get("fee_schedule_item_id")
    if column is None:
        return False
    count = (
        await db.execute(select(func.count()).select_from(table).where(column == item_id))
    ).scalar_one()
    return int(count) > 0


async def _summary_by_id(db: AsyncSession, fee_schedule_id: int) -> FeeScheduleSummary:
    row = (
        await db.execute(_summary_select().where(FeeSchedule.id == fee_schedule_id))
    ).one_or_none()
    if row is None:
        raise NotFound(
            f"Fee schedule {fee_schedule_id} does not exist",
            code="fee_schedule_not_found",
        )
    return _summary_from_row(row)


# -------------------------------------------------------------------- reads ---
async def list_fee_schedules(
    db: AsyncSession,
    *,
    school_year_id: int | None,
    level_id: int | None,
    page: PageParams,
) -> Page[FeeScheduleSummary]:
    """One page of summaries, filtered by year and/or level, ordered by id."""
    filters = []
    if school_year_id is not None:
        filters.append(FeeSchedule.school_year_id == school_year_id)
    if level_id is not None:
        filters.append(FeeSchedule.level_id == level_id)

    offset = (page.page - 1) * page.page_size
    if offset > SQLITE_INT_MAX:
        # The offset is derived, so ``page`` cannot be bounded by a plain
        # Query(le=...) in the router. Without this check SQLite raises
        # OverflowError on the bind and the client gets a 500 text/plain body
        # instead of the contract's 422 problem+json.
        raise ValidationFailed(
            "The requested page is out of range",
            code="page_out_of_range",
            errors=[
                {
                    "loc": ["query", "page"],
                    "message": "page is out of range",
                    "type": "value_error",
                }
            ],
        )

    total = int((await db.execute(select(func.count(FeeSchedule.id)).where(*filters))).scalar_one())
    rows = (
        await db.execute(
            _summary_select()
            .where(*filters)
            .order_by(FeeSchedule.id)
            .offset(offset)
            .limit(page.page_size)
        )
    ).all()
    return Page[FeeScheduleSummary](
        items=[_summary_from_row(row) for row in rows],
        total=total,
        page=page.page,
        page_size=page.page_size,
    )


async def get_fee_schedule_detail(db: AsyncSession, fee_schedule_id: int) -> FeeScheduleDetail:
    """Header totals plus the ordered item list."""
    row = (
        await db.execute(_summary_select().where(FeeSchedule.id == fee_schedule_id))
    ).one_or_none()
    if row is None:
        raise NotFound(
            f"Fee schedule {fee_schedule_id} does not exist",
            code="fee_schedule_not_found",
        )
    items = (
        (
            await db.execute(
                select(FeeScheduleItem)
                .where(FeeScheduleItem.fee_schedule_id == fee_schedule_id)
                .order_by(FeeScheduleItem.sort_order, FeeScheduleItem.id)
            )
        )
        .scalars()
        .all()
    )
    return _detail(
        _summary_from_row(row), list(items), None if row.notes is None else str(row.notes)
    )


# ---------------------------------------------------------------- mutations ---
async def create_fee_schedule(
    db: AsyncSession, *, actor: User, school_year_id: int, level_id: int
) -> FeeScheduleSummary:
    """Create the header for a year+level pair; a duplicate pair is a 409."""
    await _ensure_parents_exist(db, school_year_id=school_year_id, level_id=level_id)
    existing = (
        await db.execute(
            select(FeeSchedule.id).where(
                FeeSchedule.school_year_id == school_year_id,
                FeeSchedule.level_id == level_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            "A fee schedule already exists for that school year and level",
            code="schedule_exists",
        )

    schedule = FeeSchedule(school_year_id=school_year_id, level_id=level_id, notes=None)
    db.add(schedule)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="fee_schedule.created",
            entity_type="fee_schedule",
            entity_id=schedule.id,
            after=_snapshot(schedule),
        )
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        await _translate_integrity(db, error, level_id=level_id, school_year_id=school_year_id)

    return await _summary_by_id(db, int(schedule.id))


async def update_fee_schedule(
    db: AsyncSession, *, actor: User, fee_schedule_id: int, notes: str | None
) -> FeeScheduleDetail:
    """Replace the header notes. Notes are the only mutable header field."""
    schedule = await _get_schedule_or_404(db, fee_schedule_id)
    before = _snapshot(schedule)
    schedule.notes = notes
    await db.flush()
    await audit.record(
        db,
        actor=actor,
        action="fee_schedule.updated",
        entity_type="fee_schedule",
        entity_id=schedule.id,
        before=before,
        after=_snapshot(schedule),
    )
    await db.commit()
    return await get_fee_schedule_detail(db, fee_schedule_id)


async def add_item(
    db: AsyncSession,
    *,
    actor: User,
    fee_schedule_id: int,
    category: str,
    description: str,
    amount_minor: int,
    sort_order: int | None,
) -> FeeScheduleItem:
    """Append one line; an absent ``sort_order`` takes the next value in the schedule."""
    await _get_schedule_or_404(db, fee_schedule_id)
    order = sort_order if sort_order is not None else await _next_sort_order(db, fee_schedule_id)
    item = FeeScheduleItem(
        fee_schedule_id=fee_schedule_id,
        category=category,
        description=description,
        amount_minor=amount_minor,
        sort_order=order,
    )
    db.add(item)
    await db.flush()
    await audit.record(
        db,
        actor=actor,
        action="fee_schedule.item_created",
        entity_type="fee_schedule_item",
        entity_id=item.id,
        after=_item_snapshot(item),
    )
    await db.commit()
    return item


async def update_item(
    db: AsyncSession,
    *,
    actor: User,
    fee_schedule_id: int,
    item_id: int,
    changes: dict[str, Any],
) -> FeeScheduleItem:
    """Apply a partial update to one item; totals follow on the next read."""
    item = await _get_item_or_404(db, fee_schedule_id=fee_schedule_id, item_id=item_id)
    values = {
        key: value
        for key, value in changes.items()
        if key in ITEM_MUTABLE_FIELDS and value is not None
    }
    if not values:
        return item

    before = _item_snapshot(item)
    for key, value in values.items():
        setattr(item, key, value)
    await db.flush()
    await audit.record(
        db,
        actor=actor,
        action="fee_schedule.item_updated",
        entity_type="fee_schedule_item",
        entity_id=item.id,
        before=before,
        after=_item_snapshot(item),
    )
    await db.commit()
    return item


async def delete_item(db: AsyncSession, *, actor: User, fee_schedule_id: int, item_id: int) -> None:
    """Remove one line, unless a ledger entry already references it."""
    item = await _get_item_or_404(db, fee_schedule_id=fee_schedule_id, item_id=item_id)
    if await item_in_use(db, int(item.id)):
        raise Conflict(
            f"Fee schedule item {item_id} is referenced by a ledger entry",
            code="item_in_use",
        )
    before = _item_snapshot(item)
    entity_id = int(item.id)
    await db.delete(item)
    await db.flush()
    await audit.record(
        db,
        actor=actor,
        action="fee_schedule.item_deleted",
        entity_type="fee_schedule_item",
        entity_id=entity_id,
        before=before,
    )
    await db.commit()


async def copy_items(
    db: AsyncSession,
    *,
    actor: User,
    target_id: int,
    source_id: int,
    mode: str | None,
) -> FeeScheduleDetail:
    """Copy every item of ``source_id`` onto ``target_id``.

    The target must be empty unless ``mode='replace'``, which deletes the
    target's items first — allowed only while nothing references them, so the
    same ``item_in_use`` guard gates the replace branch.
    """
    if source_id == target_id:
        # Under mode=replace this would delete the target and then re-read the
        # now-empty source, silently wiping the price list.
        raise Conflict(
            "A fee schedule cannot be copied onto itself",
            code="copy_source_is_target",
        )
    # The check-then-write below is not atomic on its own: two concurrent copies
    # into the same empty target would both observe zero items and double it.
    await begin_immediate(db)
    await _get_schedule_or_404(db, target_id)
    await _get_schedule_or_404(db, source_id, code="source_schedule_not_found")

    existing = list(
        (
            await db.execute(
                select(FeeScheduleItem)
                .where(FeeScheduleItem.fee_schedule_id == target_id)
                .order_by(FeeScheduleItem.sort_order, FeeScheduleItem.id)
            )
        )
        .scalars()
        .all()
    )
    before_items = [_item_snapshot(item) for item in existing]

    if existing:
        if mode != DELETE_MODE:
            raise Conflict(
                "The target fee schedule already has items; "
                f"pass mode={DELETE_MODE} to replace them",
                code="copy_target_not_empty",
            )
        for item in existing:
            if await item_in_use(db, int(item.id)):
                raise Conflict(
                    f"Fee schedule item {item.id} is referenced by a ledger entry",
                    code="item_in_use",
                )
        await db.execute(
            delete(FeeScheduleItem).where(FeeScheduleItem.fee_schedule_id == target_id)
        )

    source_items = list(
        (
            await db.execute(
                select(FeeScheduleItem)
                .where(FeeScheduleItem.fee_schedule_id == source_id)
                .order_by(FeeScheduleItem.sort_order, FeeScheduleItem.id)
            )
        )
        .scalars()
        .all()
    )
    for source_item in source_items:
        db.add(
            FeeScheduleItem(
                fee_schedule_id=target_id,
                category=source_item.category,
                description=source_item.description,
                amount_minor=source_item.amount_minor,
                sort_order=source_item.sort_order,
            )
        )
    await db.flush()
    await audit.record(
        db,
        actor=actor,
        action="fee_schedule.copied",
        entity_type="fee_schedule",
        entity_id=target_id,
        before={"items": before_items},
        after={
            "source_id": source_id,
            "copied": len(source_items),
            "mode": mode or "append",
        },
    )
    await db.commit()
    return await get_fee_schedule_detail(db, target_id)
