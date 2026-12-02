"""Shared FastAPI dependencies: database session, current user, gates.

``get_db`` is the single session dependency every router uses, so a test can
override it with ``app.dependency_overrides[get_db]``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings, utcnow
from app.database import async_session_factory
from app.errors import Forbidden, Unauthorized
from app.models.session import Session as SessionRow
from app.models.user import User
from app.permissions import has_capability
from app.security import hash_token


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped session with no transaction pre-opened."""
    async with async_session_factory() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(request: Request, db: DbSession) -> User:
    """Resolve the session cookie to an active user.

    Rejects: no cookie (401), unknown or revoked token (401), expired session
    (401), inactive user (401).
    """
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise Unauthorized("Authentication required", code="not_authenticated")

    result = await db.execute(select(SessionRow).where(SessionRow.token_hash == hash_token(token)))
    row = result.scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise Unauthorized("Session is no longer valid", code="invalid_session")

    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=dt.UTC)
    if expires_at <= utcnow():
        raise Unauthorized("Session has expired", code="session_expired")

    user = await db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Account is not active", code="inactive_account")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: str) -> Callable[[User], Any]:
    """Dependency factory gating a route to one or more roles (403 otherwise)."""
    allowed = frozenset(roles)

    async def _guard(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise Forbidden(
                "Your role is not allowed to perform this action",
                code="role_not_allowed",
                extra={"required_roles": sorted(allowed)},
            )
        return user

    return _guard


def require_capability(capability: str) -> Callable[[User], Any]:
    """Dependency factory gating a route on the capability matrix (403 otherwise)."""

    async def _guard(user: CurrentUser) -> User:
        if not has_capability(user.role, capability):
            raise Forbidden(
                "Your role does not have this capability",
                code="capability_not_allowed",
                extra={"required_capability": capability},
            )
        return user

    return _guard
