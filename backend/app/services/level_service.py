"""Level master data: list, read, create and patch.

The service owns the rules and the transaction boundary: the audit row is written
in the same transaction as the change, and each mutation commits exactly once.
Rule violations are raised as ``app.errors`` subclasses (the F02 precedent), so
the router only parses, gates and serialises.

Each write pre-checks the three UNIQUE columns for a specific problem ``code``
(``level_name_taken``, ``level_code_taken``, ``level_ordinal_taken``) and still
catches ``IntegrityError``: under a create race the unique index is the only
arbiter, and the loser must get a 409 rather than a 500.

The stale-write check is a Python comparison **plus** a conditional ``UPDATE``
whose ``WHERE`` repeats the token. ``BEGIN IMMEDIATE`` is not usable on a request
route (``get_current_user`` has already opened a transaction on this session), so
without the conditional statement two concurrent PATCHes could both pass the
read-time check and the later commit would silently discard the earlier one.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.errors import Conflict, NotFound, StaleWrite
from app.models.level import Level
from app.models.user import User
from app.pagination import Page, PageParams, paginate

MUTABLE_FIELDS = frozenset({"name", "code", "stage", "ordinal", "passing_grade", "is_active"})


def _as_utc(value: dt.datetime) -> dt.datetime:
    """Normalise a stored (possibly naive) timestamp before comparing it."""
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _snapshot(level: Level) -> dict[str, object]:
    """The auditable part of a level row."""
    return {
        "name": level.name,
        "code": level.code,
        "stage": level.stage,
        "ordinal": level.ordinal,
        "passing_grade": str(level.passing_grade),
        "is_active": level.is_active,
    }


async def _ensure_unique(
    db: AsyncSession,
    *,
    name: str | None = None,
    code: str | None = None,
    ordinal: int | None = None,
    exclude_id: int | None = None,
) -> None:
    """Reject a name, code or ordinal that another row already holds."""
    conditions = []
    if name is not None:
        conditions.append(Level.name == name)
    if code is not None:
        conditions.append(Level.code == code)
    if ordinal is not None:
        conditions.append(Level.ordinal == ordinal)
    if not conditions:
        return

    statement = select(Level).where(or_(*conditions))
    if exclude_id is not None:
        statement = statement.where(Level.id != exclude_id)
    rows = (await db.execute(statement)).scalars().all()
    for row in rows:
        if name is not None and row.name == name:
            raise Conflict(f"A level named {name!r} already exists", code="level_name_taken")
        if code is not None and row.code == code:
            raise Conflict(f"A level coded {code!r} already exists", code="level_code_taken")
        if ordinal is not None and row.ordinal == ordinal:
            raise Conflict(f"Ordinal {ordinal} is already used", code="level_ordinal_taken")


async def list_levels(db: AsyncSession, *, include_inactive: bool, page: PageParams) -> Page[Level]:
    """One page of levels in progression order (``ordinal`` is UNIQUE)."""
    statement = select(Level)
    if not include_inactive:
        statement = statement.where(Level.is_active.is_(True))
    statement = statement.order_by(Level.ordinal)
    return await paginate(db, statement, page.page, page.page_size)


async def get_level(db: AsyncSession, level_id: int) -> Level:
    level = await db.get(Level, level_id)
    if level is None:
        raise NotFound(f"Level {level_id} does not exist", code="level_not_found")
    return level


async def create_level(
    db: AsyncSession,
    *,
    actor: User,
    name: str,
    code: str,
    stage: str,
    ordinal: int,
    passing_grade: Decimal,
) -> Level:
    """Create one level; 409 on any of the three duplicate keys."""
    await _ensure_unique(db, name=name, code=code, ordinal=ordinal)
    level = Level(
        name=name,
        code=code,
        stage=stage,
        ordinal=ordinal,
        passing_grade=passing_grade,
        is_active=True,
    )
    db.add(level)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="level.created",
            entity_type="level",
            entity_id=level.id,
            after=_snapshot(level),
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict(
            "A level with that name, code or ordinal already exists",
            code="level_conflict",
        ) from None
    return level


async def update_level(
    db: AsyncSession,
    *,
    actor: User,
    level_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> Level:
    """Apply a partial update, refusing a stale write and any duplicate key."""
    level = await db.get(Level, level_id)
    if level is None:
        raise NotFound(f"Level {level_id} does not exist", code="level_not_found")

    expected = None if expected_updated_at is None else _as_utc(expected_updated_at)
    if expected is not None and _as_utc(level.updated_at) != expected:
        raise StaleWrite("The level changed since it was read", code="stale_write")

    # ``None`` for a non-nullable column means "not supplied": the schema has no
    # nullable level field, so an explicit null is ignored rather than persisted.
    values = {
        key: value for key, value in changes.items() if key in MUTABLE_FIELDS and value is not None
    }
    if not values:
        return level

    before = _snapshot(level)
    await _ensure_unique(
        db,
        name=values.get("name"),
        code=values.get("code"),
        ordinal=values.get("ordinal"),
        exclude_id=level_id,
    )

    statement = update(Level).where(Level.id == level_id)
    if expected is not None:
        # Atomic guard: the row must still carry the token the client read.
        statement = statement.where(Level.updated_at == expected)
    try:
        result = await db.execute(
            statement.values(**values).execution_options(synchronize_session=False)
        )
        if expected is not None and int(getattr(result, "rowcount", 0) or 0) == 0:
            raise StaleWrite("The level changed since it was read", code="stale_write")
        await db.refresh(level)
        await audit.record(
            db,
            actor=actor,
            action="level.updated",
            entity_type="level",
            entity_id=level.id,
            before=before,
            after=_snapshot(level),
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict(
            "A level with that name, code or ordinal already exists",
            code="level_conflict",
        ) from None
    return level
