"""User administration: list, create, update, deactivate and password reset.

The service owns the rules; the router owns the status codes. Every rule
violation raises a :class:`UserDomainError` subclass, which the router
translates into the contract's problem+json response.

Transaction ownership follows ``auth_service``: the service commits exactly once
per operation and writes its audit row in that same transaction. A temporary
password exists only in the response — never in the row, the audit trail or a
log.

The last-administrator rule is a single conditional ``UPDATE``. A read-then-write
count would let two concurrent deactivations both pass — the feature file's
Traps section calls this out — and ``BEGIN IMMEDIATE`` is not available on a
request route because ``get_current_user`` has already opened a transaction on
the request's session.
"""

from __future__ import annotations

import secrets

from anyio import to_thread
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.models.user import User
from app.pagination import Page, PageParams, paginate
from app.permissions import ADMINISTRATOR
from app.schemas.common import Role
from app.security import hash_password
from app.services.auth_service import _revoke_sessions, normalise_email

# token_urlsafe(12) is 16 characters: above the 12-character policy floor.
TEMPORARY_PASSWORD_BYTES = 12


# --------------------------------------------------------- domain errors ---
class UserDomainError(Exception):
    """Base class for a rule violation the router turns into a 4xx."""


class UserNotFound(UserDomainError):
    """No row with that id."""


class EmailAlreadyExists(UserDomainError):
    """The email is taken, compared case-insensitively."""


class SelfLockout(UserDomainError):
    """The acting administrator tried to deactivate or demote themselves."""


class LastAdministrator(UserDomainError):
    """The change would leave the school with no active administrator."""


# ----------------------------------------------------------------- helpers ---
def generate_temporary_password() -> str:
    """A one-time password that satisfies the 12-character policy."""
    return secrets.token_urlsafe(TEMPORARY_PASSWORD_BYTES)


def _snapshot(user: User) -> dict[str, object]:
    """The auditable part of a user row — never the credential."""
    return {
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
    }


def _escape_like(text: str) -> str:
    """Escape the LIKE metacharacters so a search for ``100%`` means literally that."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _email_taken(db: AsyncSession, email: str) -> bool:
    """``users.email`` is UNIQUE COLLATE NOCASE, so ``==`` is already case-insensitive."""
    result = await db.execute(select(User.id).where(User.email == email).limit(1))
    return result.scalar_one_or_none() is not None


async def revoke_sessions(db: AsyncSession, user_id: int) -> int:
    """Revoke every live session of a user; does **not** commit (the caller owns the tx)."""
    return await _revoke_sessions(db, user_id, keep_token_hash=None)


# -------------------------------------------------------------------- list ---
async def list_users(
    db: AsyncSession,
    *,
    q: str | None = None,
    role: Role | None = None,
    is_active: bool | None = None,
    page: PageParams,
) -> Page[User]:
    """One page of accounts, newest filters applied and ordered by id."""
    statement = select(User)
    if q:
        pattern = f"%{_escape_like(q)}%"
        statement = statement.where(
            or_(
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
            )
        )
    if role is not None:
        statement = statement.where(User.role == role)
    if is_active is not None:
        statement = statement.where(User.is_active.is_(is_active))
    return await paginate(db, statement, page.page, page.page_size)


# ------------------------------------------------------------------ create ---
async def create_user(
    db: AsyncSession, *, actor: User, email: str, full_name: str, role: Role
) -> tuple[User, str]:
    """Create one account and return it with its one-time temporary password."""
    normalised = normalise_email(email)
    if await _email_taken(db, normalised):
        raise EmailAlreadyExists(f"{normalised} is already registered")
    password = generate_temporary_password()
    user = User(
        email=normalised,
        full_name=full_name,
        role=role,
        password_hash=await to_thread.run_sync(hash_password, password),
        is_active=True,
        must_change_password=True,
    )
    db.add(user)
    try:
        await db.flush()
        await audit.record(
            db,
            actor=actor,
            action="user.created",
            entity_type="user",
            entity_id=user.id,
            after=_snapshot(user),
        )
        await db.commit()
    except IntegrityError:
        # Two concurrent creates can both pass the pre-check: the unique index on
        # users.email is the only real arbiter, and the loser must get the
        # contract's 409 problem+json rather than a 500.
        await db.rollback()
        raise EmailAlreadyExists(f"{normalised} is already registered") from None
    return user, password


# ------------------------------------------------------------------ update ---
async def update_user(
    db: AsyncSession,
    *,
    actor: User,
    user_id: int,
    full_name: str | None = None,
    role: Role | None = None,
    is_active: bool | None = None,
) -> User:
    """Apply a partial update, refusing self-lockout and a zero-administrator state."""
    user = await db.get(User, user_id)
    if user is None:
        raise UserNotFound(f"User {user_id} does not exist")
    if actor.id == user.id and (is_active is False or (role is not None and role != user.role)):
        raise SelfLockout(
            "An administrator cannot deactivate or change the role of their own account"
        )

    values: dict[str, object] = {}
    if full_name is not None:
        values["full_name"] = full_name
    if role is not None:
        values["role"] = role
    if is_active is not None:
        values["is_active"] = is_active
    if not values:
        return user

    before = _snapshot(user)
    leaves_no_administrator = (
        user.role == ADMINISTRATOR
        and user.is_active
        and ((role is not None and role != ADMINISTRATOR) or is_active is False)
    )

    statement = update(User).where(User.id == user_id)
    if leaves_no_administrator:
        # Atomic guard: the count is evaluated by the same writing statement, so a
        # second concurrent deactivation sees the first one's committed state.
        remaining = (
            select(func.count())
            .select_from(User)
            .where(
                User.role == ADMINISTRATOR,
                User.is_active.is_(True),
                User.id != user_id,
            )
            .scalar_subquery()
        )
        statement = statement.where(remaining > 0)

    result = await db.execute(
        statement.values(**values).execution_options(synchronize_session=False)
    )
    changed = int(getattr(result, "rowcount", 0) or 0)
    if leaves_no_administrator and changed == 0:
        raise LastAdministrator("The school must keep at least one active administrator")

    revoked = await revoke_sessions(db, user_id) if is_active is False else 0
    await db.refresh(user)
    await audit.record(
        db,
        actor=actor,
        action="user.updated",
        entity_type="user",
        entity_id=user.id,
        before=before,
        after={**_snapshot(user), "revoked_sessions": revoked},
    )
    await db.commit()
    return user


async def set_active(db: AsyncSession, *, actor: User, user_id: int, is_active: bool) -> User:
    """Activate or deactivate one account (deactivation revokes its sessions)."""
    return await update_user(db, actor=actor, user_id=user_id, is_active=is_active)


# ------------------------------------------------------------------- reset ---
async def reset_password(db: AsyncSession, *, actor: User, user_id: int) -> str:
    """Set a one-time password, force rotation and revoke every live session."""
    user = await db.get(User, user_id)
    if user is None:
        raise UserNotFound(f"User {user_id} does not exist")

    password = generate_temporary_password()
    user.password_hash = await to_thread.run_sync(hash_password, password)
    user.must_change_password = True
    # A reset has to be usable: clear the lockout window the old password tripped.
    user.failed_attempts = 0
    user.locked_until = None
    revoked = await revoke_sessions(db, user_id)
    await audit.record(
        db,
        actor=actor,
        action="user.password_reset",
        entity_type="user",
        entity_id=user.id,
        after={
            "email": user.email,
            "must_change_password": True,
            "revoked_sessions": revoked,
        },
    )
    await db.commit()
    return password
