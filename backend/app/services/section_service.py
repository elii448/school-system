"""Section master data: list, read, create and patch.

Same transaction discipline as ``level_service``: one commit per mutation with the
audit row inside it, and every rule violation raised as an ``app.errors``
subclass.

Two rules are specific to sections. A dangling ``level_id`` is a **body validation
failure** (422), not a missing resource: 404 in the contract means "no section
with that id". And ``capacity`` has three states — omitted (leave alone), an
integer (must be positive) and explicit ``null`` (clear it) — so the service
merges the caller's present keys rather than treating ``None`` as absent.

The stale-write check is a Python comparison plus a conditional ``UPDATE`` whose
``WHERE`` repeats the token; see ``level_service`` for why ``BEGIN IMMEDIATE`` is
not an option here.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.errors import Conflict, NotFound, StaleWrite, ValidationFailed
from app.models.level import Level
from app.models.section import Section
from app.models.user import User
from app.pagination import Page, PageParams, paginate

MUTABLE_FIELDS = frozenset({"school_year_id", "level_id", "name", "capacity", "is_active"})


def _as_utc(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(section: Section) -> dict[str, object]:
    """The auditable part of a section row."""
    return {
        "school_year_id": section.school_year_id,
        "level_id": section.level_id,
        "name": section.name,
        "capacity": section.capacity,
        "is_active": section.is_active,
    }


def _level_error(level_id: int) -> ValidationFailed:
    """A dangling ``level_id`` is a body failure, not a 404 on the section."""
    detail = f"Level {level_id} does not exist"
    return ValidationFailed(
        detail,
        code="level_not_found",
        # Same member shape the kernel emits for RequestValidationError.
        errors=[{"loc": ["body", "level_id"], "message": detail, "type": "value_error"}],
    )


def _translate_integrity(error: IntegrityError, *, level_id: int) -> None:
    """Map the constraint the index enforced onto the contract's status codes."""
    message = str(getattr(error, "orig", error)).upper()
    if "FOREIGN KEY" in message:
        raise _level_error(level_id) from None
    raise Conflict(
        "A section with that name already exists in this year and level",
        code="section_name_taken",
    ) from None


async def _ensure_level_exists(db: AsyncSession, level_id: int) -> None:
    if await db.get(Level, level_id) is None:
        raise _level_error(level_id)


async def _ensure_unique(
    db: AsyncSession,
    *,
    level_id: int,
    school_year_id: int,
    name: str,
    exclude_id: int | None = None,
) -> None:
    statement = select(Section.id).where(
        Section.level_id == level_id,
        Section.school_year_id == school_year_id,
        Section.name == name,
    )
    if exclude_id is not None:
        statement = statement.where(Section.id != exclude_id)
    if (await db.execute(statement.limit(1))).scalar_one_or_none() is not None:
        raise Conflict(
            f"Section {name!r} already exists in this year and level",
            code="section_name_taken",
        )


async def list_sections(
    db: AsyncSession,
    *,
    school_year_id: int | None,
    level_id: int | None,
    include_inactive: bool,
    page: PageParams,
) -> Page[Section]:
    """One page of sections, ordered by ``(level_id, name)`` and tie-broken by year and id."""
    statement = select(Section)
    if school_year_id is not None:
        statement = statement.where(Section.school_year_id == school_year_id)
    if level_id is not None:
        statement = statement.where(Section.level_id == level_id)
    if not include_inactive:
        statement = statement.where(Section.is_active.is_(True))
    # The contract's order is (level_id, name); year and id make it total, so a name
    # that repeats across years cannot make pagination skip or duplicate a row.
    statement = statement.order_by(
        Section.level_id, Section.name, Section.school_year_id, Section.id
    )
    return await paginate(db, statement, page.page, page.page_size)


async def get_section(db: AsyncSession, section_id: int) -> Section:
    section = await db.get(Section, section_id)
    if section is None:
        raise NotFound(f"Section {section_id} does not exist", code="section_not_found")
    return section


async def create_section(
    db: AsyncSession,
    *,
    actor: User,
    school_year_id: int,
    level_id: int,
    name: str,
    capacity: int | None,
) -> Section:
    await _ensure_level_exists(db, level_id)
    await _ensure_unique(db, level_id=level_id, school_year_id=school_year_id, name=name)
    section = Section(
        school_year_id=school_year_id,
        level_id=level_id,
        name=name,
        capacity=capacity,
        is_active=True,
    )
    db.add(section)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="section.created",
            entity_type="section",
            entity_id=section.id,
            after=_snapshot(section),
        )
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        _translate_integrity(error, level_id=level_id)
    return section


async def update_section(
    db: AsyncSession,
    *,
    actor: User,
    section_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> Section:
    """Apply a partial update, re-checking the merged row's uniqueness."""
    section = await db.get(Section, section_id)
    if section is None:
        raise NotFound(f"Section {section_id} does not exist", code="section_not_found")

    expected = None if expected_updated_at is None else _as_utc(expected_updated_at)
    if expected is not None and _as_utc(section.updated_at) != expected:
        raise StaleWrite("The section changed since it was read", code="stale_write")

    # ``capacity`` is the only nullable field: an explicit null clears it, while
    # omitting the key leaves it alone. Every other null means "not supplied".
    values: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in MUTABLE_FIELDS:
            continue
        if value is None and key != "capacity":
            continue
        values[key] = value
    if not values:
        return section

    before = _snapshot(section)
    target_level = int(values.get("level_id", section.level_id))
    target_year = int(values.get("school_year_id", section.school_year_id))
    target_name = str(values.get("name", section.name))
    if "level_id" in values:
        await _ensure_level_exists(db, target_level)
    await _ensure_unique(
        db,
        level_id=target_level,
        school_year_id=target_year,
        name=target_name,
        exclude_id=section_id,
    )

    statement = update(Section).where(Section.id == section_id)
    if expected is not None:
        # Atomic guard: the row must still carry the token the client read.
        statement = statement.where(Section.updated_at == expected)
    try:
        result = await db.execute(
            statement.values(**values).execution_options(synchronize_session=False)
        )
        if expected is not None and int(getattr(result, "rowcount", 0) or 0) == 0:
            raise StaleWrite("The section changed since it was read", code="stale_write")
        await db.refresh(section)
        await audit.record(
            db,
            actor=actor,
            action="section.updated",
            entity_type="section",
            entity_id=section.id,
            before=before,
            after=_snapshot(section),
        )
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        _translate_integrity(error, level_id=target_level)
    return section
