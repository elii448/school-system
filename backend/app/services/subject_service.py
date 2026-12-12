"""Subject master data: list, read, create and patch.

Same transaction discipline as ``level_service``: one commit per mutation with
the audit row inside it, and every rule violation raised as an ``app.errors``
subclass.

Two rules are specific to subjects. Uniqueness of ``code`` is case-insensitive
after trim, while the stored value keeps the caller's display case — which the
``NOCASE`` collation gives for free, so the pre-check select is simply
``Subject.code == code``. And ``description`` is the only nullable column, so an
explicit ``null`` clears it while every other field's ``None`` means "not
supplied".

The stale-write check is a Python comparison **plus** a conditional ``UPDATE``
whose ``WHERE`` repeats the token. ``BEGIN IMMEDIATE`` is not usable on a
request route (``get_current_user`` has already opened a transaction on this
session), so without the conditional statement two concurrent PATCHes could both
pass the read-time check and the later commit would silently discard the earlier
one.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.errors import Conflict, NotFound, StaleWrite
from app.models.subject import Subject
from app.models.user import User
from app.pagination import Page, PageParams, paginate

MUTABLE_FIELDS = frozenset({"code", "name", "description", "is_active"})


def _as_utc(value: dt.datetime) -> dt.datetime:
    """Normalise a stored (possibly naive) timestamp before comparing it."""
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def _escape_like(text: str) -> str:
    """Escape the LIKE metacharacters so a search for ``MAT%`` means literally that."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _snapshot(subject: Subject) -> dict[str, object]:
    """The auditable part of a subject row."""
    return {
        "code": subject.code,
        "name": subject.name,
        "description": subject.description,
        "is_active": subject.is_active,
    }


async def _code_taken(db: AsyncSession, code: str, *, exclude_id: int | None = None) -> bool:
    """``subjects.code`` is UNIQUE COLLATE NOCASE, so ``==`` is already case-insensitive."""
    statement = select(Subject.id).where(Subject.code == code).limit(1)
    if exclude_id is not None:
        statement = statement.where(Subject.id != exclude_id)
    return (await db.execute(statement)).scalar_one_or_none() is not None


async def list_subjects(
    db: AsyncSession,
    *,
    q: str | None,
    include_inactive: bool,
    page: PageParams,
) -> Page[Subject]:
    """One page of subjects in code order, active only unless asked otherwise."""
    statement = select(Subject)
    if not include_inactive:
        statement = statement.where(Subject.is_active.is_(True))
    if q is not None and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        statement = statement.where(
            or_(
                Subject.code.ilike(pattern, escape="\\"),
                Subject.name.ilike(pattern, escape="\\"),
            )
        )
    statement = statement.order_by(Subject.code)
    return await paginate(db, statement, page.page, page.page_size)


async def get_subject(db: AsyncSession, subject_id: int) -> Subject:
    subject = await db.get(Subject, subject_id)
    if subject is None:
        raise NotFound(f"Subject {subject_id} does not exist", code="subject_not_found")
    return subject


async def create_subject(
    db: AsyncSession,
    *,
    actor: User,
    code: str,
    name: str,
    description: str | None,
) -> Subject:
    """Create one subject; 409 on a duplicate code."""
    if await _code_taken(db, code):
        raise Conflict(f"Subject code {code!r} is already taken", code="subject_code_taken")
    subject = Subject(code=code, name=name, description=description, is_active=True)
    db.add(subject)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="subject.created",
            entity_type="subject",
            entity_id=subject.id,
            after=_snapshot(subject),
        )
        await db.commit()
    except IntegrityError:
        # The unique index is the arbiter of a create race: the loser gets a 409.
        await db.rollback()
        raise Conflict("A subject with that code already exists", code="subject_conflict") from None
    return subject


async def update_subject(
    db: AsyncSession,
    *,
    actor: User,
    subject_id: int,
    changes: dict[str, Any],
    expected_updated_at: dt.datetime | None,
) -> Subject:
    """Apply a partial update, refusing a stale write and any duplicate code."""
    subject = await db.get(Subject, subject_id)
    if subject is None:
        raise NotFound(f"Subject {subject_id} does not exist", code="subject_not_found")

    expected = None if expected_updated_at is None else _as_utc(expected_updated_at)
    if expected is not None and _as_utc(subject.updated_at) != expected:
        raise StaleWrite("The subject changed since it was read", code="stale_write")

    # ``description`` is the only nullable field: an explicit null clears it,
    # while omitting the key leaves it alone. Every other null means "not supplied".
    values: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in MUTABLE_FIELDS:
            continue
        if value is None and key != "description":
            continue
        values[key] = value
    if not values:
        return subject

    before = _snapshot(subject)
    new_code = values.get("code")
    if new_code is not None and await _code_taken(db, new_code, exclude_id=subject_id):
        raise Conflict(f"Subject code {new_code!r} is already taken", code="subject_code_taken")

    statement = update(Subject).where(Subject.id == subject_id)
    if expected is not None:
        # Atomic guard: the row must still carry the token the client read.
        statement = statement.where(Subject.updated_at == expected)
    try:
        result = await db.execute(
            statement.values(**values).execution_options(synchronize_session=False)
        )
        if expected is not None and int(getattr(result, "rowcount", 0) or 0) == 0:
            raise StaleWrite("The subject changed since it was read", code="stale_write")
        await db.refresh(subject)
        await audit.record(
            db,
            actor=actor,
            action="subject.updated",
            entity_type="subject",
            entity_id=subject.id,
            before=before,
            after=_snapshot(subject),
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict("A subject with that code already exists", code="subject_conflict") from None
    return subject
