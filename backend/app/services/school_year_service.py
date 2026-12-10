"""School years: list, read, create, patch and activate.

The write lock is the point of this module. ``school_years`` has no database
constraint behind "two years may not overlap", so a plain check-then-insert
would let two concurrent requests both pass the overlap query. ``create``,
``update`` and ``activate`` therefore issue ``BEGIN IMMEDIATE`` (see
``app.database.begin_immediate``) as their first statement, before any read,
which serialises them on SQLite's single writer. That guard is deliberately not
conditional on ``session.in_transaction()``: after ``get_current_user``'s SELECTs
the Session reports a transaction while the DBAPI has not issued ``BEGIN``, so
the guard would silently skip the lock.

Activation is the only way to change the active year. There is no deactivate
endpoint: clearing the only active year would leave the school in a state the
PRD never describes, and the "no deactivation" rule would be bypassable through
PATCH if ``is_active`` were mutable there — hence ``MUTABLE_FIELDS``. An
explicit ``null`` for a non-nullable field in a PATCH body is "not supplied":
skipping it is the only way to stay honest to the column's NOT NULL, and a patch
with no effective changes writes no audit row.

Overlap is inclusive at both ends: ``other.start_date <= new_end and
new_start <= other.end_date``. A shared boundary day is a conflict, the day
after another year ends is not.

An inverted or empty range is ``invalid_date_range`` (422), not a 409: it is a
body mistake, and both ``create`` and ``update`` raise it from here so create,
two-date PATCH and one-date PATCH all answer with the same problem code.

Activation is idempotent: activating the already-active year returns the row
without an UPDATE and without an audit row. The previous active year is read
*after* the lock and *before* the clearing UPDATE, so the audit row records what
really changed even when two activations arrive together. The partial unique
index is the last line of defence: if anything got past the lock, the second
active row would raise ``IntegrityError`` and become a 409, never a 500.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.database import begin_immediate
from app.errors import Conflict, NotFound, StaleWrite, ValidationFailed
from app.models.school_year import SchoolYear
from app.models.user import User
from app.pagination import Page, PageParams, paginate

# ``is_active`` is not mutable: changing the active year goes through /activate.
MUTABLE_FIELDS = frozenset({"name", "start_date", "end_date"})


def _as_utc(value: dt.datetime) -> dt.datetime:
    """Normalise a stored (possibly naive) timestamp before comparing it."""
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(year: SchoolYear) -> dict[str, object]:
    """The auditable part of a school year row."""
    return {
        "name": year.name,
        "start_date": year.start_date.isoformat(),
        "end_date": year.end_date.isoformat(),
        "is_active": year.is_active,
    }


async def _name_taken(db: AsyncSession, name: str, *, exclude_id: int | None = None) -> bool:
    statement = select(SchoolYear.id).where(SchoolYear.name == name).limit(1)
    if exclude_id is not None:
        statement = statement.where(SchoolYear.id != exclude_id)
    return (await db.execute(statement)).scalar_one_or_none() is not None


async def _overlapping_year(
    db: AsyncSession,
    *,
    start_date: dt.date,
    end_date: dt.date,
    exclude_id: int | None = None,
) -> SchoolYear | None:
    """Any other year whose inclusive range intersects ``[start_date, end_date]``."""
    statement = select(SchoolYear).where(
        SchoolYear.start_date <= end_date,
        start_date <= SchoolYear.end_date,
    )
    if exclude_id is not None:
        statement = statement.where(SchoolYear.id != exclude_id)
    return (await db.execute(statement.limit(1))).scalar_one_or_none()


async def _ensure_no_overlap(
    db: AsyncSession,
    *,
    start_date: dt.date,
    end_date: dt.date,
    exclude_id: int | None = None,
) -> None:
    other = await _overlapping_year(
        db, start_date=start_date, end_date=end_date, exclude_id=exclude_id
    )
    if other is not None:
        raise Conflict(
            f"{other.name} ({other.start_date.isoformat()}..{other.end_date.isoformat()}) "
            "overlaps that range",
            code="overlapping_year",
        )


def _invalid_range() -> ValidationFailed:
    """A merged range that is empty or inverted is a body failure, not a 409."""
    detail = "end_date must be after start_date"
    return ValidationFailed(
        detail,
        code="invalid_date_range",
        # Same member shape the kernel emits for RequestValidationError.
        errors=[{"loc": ["body", "end_date"], "message": detail, "type": "value_error"}],
    )


async def _load(db: AsyncSession, school_year_id: int) -> SchoolYear:
    year = await db.get(SchoolYear, school_year_id)
    if year is None:
        raise NotFound(f"School year {school_year_id} does not exist", code="school_year_not_found")
    return year


async def _current_active(db: AsyncSession) -> SchoolYear | None:
    """The active year, if any; never a 404 — activation needs it as audit context."""
    result = await db.execute(select(SchoolYear).where(SchoolYear.is_active.is_(True)).limit(1))
    return result.scalar_one_or_none()


async def list_school_years(
    db: AsyncSession, *, include_inactive: bool, page: PageParams
) -> Page[SchoolYear]:
    """One page of years, newest first, hiding the inactive ones unless asked."""
    statement = select(SchoolYear)
    if not include_inactive:
        statement = statement.where(SchoolYear.is_active.is_(True))
    # Written explicitly: ``paginate`` only injects ``ORDER BY id`` when the
    # statement carries no ordering at all, so this is the contract's order.
    statement = statement.order_by(SchoolYear.start_date.desc(), SchoolYear.id.desc())
    return await paginate(db, statement, page.page, page.page_size)


async def get_school_year(db: AsyncSession, school_year_id: int) -> SchoolYear:
    return await _load(db, school_year_id)


async def get_active_school_year(db: AsyncSession) -> SchoolYear:
    year = await _current_active(db)
    if year is None:
        raise NotFound("No school year is active", code="no_active_year")
    return year


async def create_school_year(
    db: AsyncSession,
    *,
    actor: User,
    name: str,
    start_date: dt.date,
    end_date: dt.date,
) -> SchoolYear:
    """Create one inactive year; 409 on a duplicate name or an overlapping range."""
    await begin_immediate(db)
    # The schema cannot see a merged patch, so the service owns the ordering
    # check; doing it for create too keeps one code for one semantic failure.
    if end_date <= start_date:
        raise _invalid_range()
    if await _name_taken(db, name):
        raise Conflict(f"School year {name!r} already exists", code="school_year_name_taken")
    await _ensure_no_overlap(db, start_date=start_date, end_date=end_date)

    year = SchoolYear(name=name, start_date=start_date, end_date=end_date, is_active=False)
    db.add(year)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="school_year.created",
            entity_type="school_year",
            entity_id=year.id,
            after=_snapshot(year),
        )
        await db.commit()
    except IntegrityError:
        # The unique name index is the arbiter of a create race: the loser gets a 409.
        await db.rollback()
        raise Conflict(
            "A school year with that name already exists", code="school_year_conflict"
        ) from None
    return year


async def update_school_year(
    db: AsyncSession,
    *,
    actor: User,
    school_year_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> SchoolYear:
    """Apply a partial update, refusing a stale write, a bad range and an overlap."""
    await begin_immediate(db)
    year = await _load(db, school_year_id)

    expected = None if expected_updated_at is None else _as_utc(expected_updated_at)
    if expected is not None and _as_utc(year.updated_at) != expected:
        raise StaleWrite("The school year changed since it was read", code="stale_write")

    # Every mutable column is NOT NULL, so an explicit null is "not supplied".
    values: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in MUTABLE_FIELDS or value is None:
            continue
        values[key] = value
    if not values:
        # Close the write lock before the no-op response. Rollback expires the
        # instance, so reload it to keep the router's model_validate safe.
        await db.rollback()
        await db.refresh(year)
        return year

    # Merge first: a one-date patch is only judgeable against the stored row.
    merged_start = values.get("start_date", year.start_date)
    merged_end = values.get("end_date", year.end_date)
    if merged_end <= merged_start:
        raise _invalid_range()

    before = _snapshot(year)
    new_name = values.get("name")
    if new_name is not None and await _name_taken(db, new_name, exclude_id=school_year_id):
        raise Conflict(f"School year {new_name!r} already exists", code="school_year_name_taken")
    await _ensure_no_overlap(
        db, start_date=merged_start, end_date=merged_end, exclude_id=school_year_id
    )

    try:
        # The write lock is already held, so the read-time comparison above is
        # authoritative; no conditional WHERE is needed to close the race.
        await db.execute(
            update(SchoolYear)
            .where(SchoolYear.id == school_year_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        await db.refresh(year)
        await audit.record(
            db,
            actor=actor,
            action="school_year.updated",
            entity_type="school_year",
            entity_id=school_year_id,
            before=before,
            after=_snapshot(year),
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict(
            "A school year with that name already exists", code="school_year_conflict"
        ) from None
    return year


async def activate_school_year(db: AsyncSession, *, actor: User, school_year_id: int) -> SchoolYear:
    """Make one year the only active one, in a single locked transaction."""
    await begin_immediate(db)
    target = await _load(db, school_year_id)
    if target.is_active:
        # Idempotent: no UPDATE, no audit row, no timestamp change. Release the
        # write lock now, then reload the expired instance for the response.
        await db.rollback()
        await db.refresh(target)
        return target

    # Read the previous active year after the lock and before the updates, so
    # the audit row names what this call actually replaced.
    previous = await _current_active(db)

    await db.execute(
        update(SchoolYear)
        .where(SchoolYear.is_active.is_(True), SchoolYear.id != school_year_id)
        .values(is_active=False)
        .execution_options(synchronize_session=False)
    )

    try:
        await db.execute(
            update(SchoolYear)
            .where(SchoolYear.id == school_year_id)
            .values(is_active=True)
            .execution_options(synchronize_session=False)
        )
        await db.refresh(target)
        await audit.record(
            db,
            actor=actor,
            action="school_year.activated",
            entity_type="school_year",
            entity_id=school_year_id,
            before={
                "school_year_id": school_year_id,
                "previous_active_id": previous.id if previous else None,
            },
            after={"school_year_id": school_year_id, "is_active": True},
        )
        await db.commit()
    except IntegrityError:
        # Backstop only: the lock normally prevents this, the index guarantees it.
        await db.rollback()
        raise Conflict(
            "Another school year became active first", code="school_year_conflict"
        ) from None
    return target
