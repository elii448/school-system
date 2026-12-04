"""Authentication service: credentials, sessions, lockout and password rotation.

The login rate limiter is an in-process, per-client-IP sliding window. That is
adequate because the API runs as a single uvicorn worker (``make api``): with
more workers every process would keep its own window and multiply the effective
limit. It is deliberately not a new dependency — ``pyproject.toml`` is shared and
``slowapi`` is not installed. ``/auth/change-password`` has its own bucket so a
login flood cannot lock a ``must_change_password`` user out of the only flow
that lets them back in.

``login`` takes the SQLite write lock (``BEGIN IMMEDIATE``) before it reads the
user, so the ``failed_attempts`` read-modify-write can never lose an increment
under a parallel guessing burst — a plain SELECT/UPDATE pair would let two
concurrent requests both write ``N + 1`` and the lockout would never trip.
Argon2 runs in a worker thread: it is CPU-bound and must not stall the event
loop while the write lock is held.

Every failure path that mutated state commits *before* raising: ``get_db``
closes the request session without committing, so an uncommitted
``failed_attempts``/``locked_until``/audit write would be rolled back by the
error response itself.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import math
import threading
import time
from collections import deque

from anyio import to_thread
from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.config import settings, utcnow
from app.database import begin_immediate
from app.dependencies import get_current_user
from app.errors import (
    BadRequest,
    Forbidden,
    Locked,
    TooManyRequests,
    Unauthorized,
    ValidationFailed,
)
from app.models.session import Session as SessionRow
from app.models.user import User
from app.security import hash_password, hash_token, new_session_token, verify_password

# Verified for unknown emails so a miss costs the same Argon2 work as a hit.
_DUMMY_PASSWORD_HASH = hash_password("dummy-password-not-used")

ROTATION_TICKET_TTL_SECONDS = 600
ROTATION_TICKET_PURPOSE = "password_change"

LOGIN_RATE_LIMIT_MAX_ATTEMPTS = 10
LOGIN_RATE_LIMIT_WINDOW_SECONDS = 60.0

# Per-process, per-(bucket, client-IP) attempt timestamps (see the docstring).
_login_attempts: dict[str, deque[float]] = {}
_login_attempts_lock = threading.Lock()


# ----------------------------------------------------------------- helpers ---
def normalise_email(email: str) -> str:
    """Trim and lowercase; stored emails are compared case-insensitively."""
    return email.strip().lower()


def client_ip(request: Request) -> str:
    """The peer address; ``None`` only for an in-process transport without one."""
    return request.client.host if request.client else "unknown"


def as_utc(value: dt.datetime | None) -> dt.datetime | None:
    """SQLite hands back naive datetimes; comparing them needs aware ones."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=dt.UTC)
    return value


def retry_after_seconds(until: dt.datetime, now: dt.datetime) -> int:
    """Whole seconds a client should wait, always at least one."""
    return max(1, math.ceil((until - now).total_seconds()))


def _locked_error(seconds: int) -> Locked:
    return Locked(
        f"Account is locked; try again in {seconds} seconds",
        code="account_locked",
        extra={"retry_after_seconds": seconds},
        headers={"Retry-After": str(seconds)},
    )


def _invalid_ticket() -> Unauthorized:
    return Unauthorized("Rotation ticket is not valid", code="invalid_rotation_ticket")


# --------------------------------------------------------------- rate limit ---
def check_login_rate_limit(ip: str, *, bucket: str = "login") -> None:
    """Count this attempt against ``ip`` in ``bucket``; 429 when it is full.

    Runs before any database work or Argon2 verification, so a flood costs one
    lock acquisition instead of a hash. The change-password bucket is separate:
    a bearer ticket must not be an unthrottled password oracle, but login
    traffic must not block the forced-rotation flow either.
    """
    key = f"{bucket}:{ip or 'unknown'}"
    now = time.monotonic()
    with _login_attempts_lock:
        window = _login_attempts.setdefault(key, deque())
        while window and now - window[0] > LOGIN_RATE_LIMIT_WINDOW_SECONDS:
            window.popleft()
        if len(window) >= LOGIN_RATE_LIMIT_MAX_ATTEMPTS:
            seconds = max(1, math.ceil(LOGIN_RATE_LIMIT_WINDOW_SECONDS - (now - window[0])))
            raise TooManyRequests(
                "Too many login attempts; try again later",
                code="too_many_requests",
                extra={"retry_after_seconds": seconds},
                headers={"Retry-After": str(seconds)},
            )
        window.append(now)


def reset_login_rate_limit() -> None:
    """Clear every in-process window (tests use this for isolation)."""
    with _login_attempts_lock:
        _login_attempts.clear()


# -------------------------------------------------------- rotation tickets ---
def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(encoded_payload: str) -> bytes:
    return hmac.new(
        settings.secret_key.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()


def mint_rotation_ticket(user_id: int) -> str:
    """A short-lived, signed ``password_change`` ticket (stdlib only)."""
    payload = {
        "exp": int(utcnow().timestamp()) + ROTATION_TICKET_TTL_SECONDS,
        "purpose": ROTATION_TICKET_PURPOSE,
        "uid": user_id,
    }
    encoded = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{encoded}.{_b64encode(_sign(encoded))}"


def decode_rotation_ticket(ticket: str) -> int:
    """Return the ticket's user id, or raise 401 ``invalid_rotation_ticket``."""
    try:
        encoded, signature = ticket.split(".", 1)
        if not hmac.compare_digest(_b64decode(signature), _sign(encoded)):
            raise _invalid_ticket()
        payload = json.loads(_b64decode(encoded))
        if payload.get("purpose") != ROTATION_TICKET_PURPOSE:
            raise _invalid_ticket()
        if int(payload["exp"]) <= int(utcnow().timestamp()):
            raise _invalid_ticket()
        return int(payload["uid"])
    except (ValueError, KeyError, TypeError):
        raise _invalid_ticket() from None


# ----------------------------------------------------------------- sessions ---
async def _revoke_sessions(db: AsyncSession, user_id: int, *, keep_token_hash: str | None) -> int:
    """Revoke every live session of a user except the one presenting the token."""
    statement = update(SessionRow).where(
        SessionRow.user_id == user_id, SessionRow.revoked_at.is_(None)
    )
    if keep_token_hash is not None:
        statement = statement.where(SessionRow.token_hash != keep_token_hash)
    result = await db.execute(statement.values(revoked_at=utcnow()))
    return int(getattr(result, "rowcount", 0) or 0)


# -------------------------------------------------------------------- login ---
async def login(
    db: AsyncSession, *, email: str, password: str, request: Request
) -> tuple[User, str]:
    """Authenticate a user and start a session.

    Returns the user and the raw session token (the caller sets the cookie).
    Every rejection raises an ``AppError`` and its audit row is committed first.
    """
    ip = client_ip(request)
    check_login_rate_limit(ip)
    # Serialise the credential + counter transaction: see the module docstring.
    await begin_immediate(db)

    normalised = normalise_email(email)
    result = await db.execute(select(User).where(User.email == normalised))
    user = result.scalar_one_or_none()

    if user is None:
        await to_thread.run_sync(verify_password, password, _DUMMY_PASSWORD_HASH)
        await audit.record(
            db,
            actor=None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=None,
            after={"email": normalised, "reason": "invalid_credentials", "ip": ip},
        )
        await db.commit()
        raise Unauthorized("Invalid email or password", code="invalid_credentials")

    if not user.is_active:
        # Deliberately 403 without a password check: the account is not a valid
        # principal at all, so credentials can neither help nor leak.
        raise Forbidden("This account is not active", code="account_inactive")

    now = utcnow()
    locked_until = as_utc(user.locked_until)
    if locked_until is not None:
        if locked_until > now:
            raise _locked_error(retry_after_seconds(locked_until, now))
        # The lock has expired: start a clean failure window. The stored count
        # is only cleared here, never while the lock is still in force.
        user.failed_attempts = 0
        user.locked_until = None

    if not await to_thread.run_sync(verify_password, password, user.password_hash):
        attempts = (user.failed_attempts or 0) + 1
        user.failed_attempts = attempts
        trip = attempts >= settings.login_max_failures
        lock_until: dt.datetime | None = None
        if trip:
            lock_until = now + dt.timedelta(minutes=settings.login_lockout_minutes)
            user.locked_until = lock_until
            # Keep the counter at the threshold: a locked row that read
            # failed_attempts=0 could not be told apart from an admin lock.
            user.failed_attempts = settings.login_max_failures
        await audit.record(
            db,
            actor=user,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id,
            after={
                "email": user.email,
                "reason": "invalid_credentials",
                "failed_attempts": attempts,
                "locked_until": lock_until.isoformat() if lock_until else None,
                "ip": ip,
            },
        )
        await db.commit()
        if trip and lock_until is not None:
            raise _locked_error(retry_after_seconds(lock_until, now))
        raise Unauthorized("Invalid email or password", code="invalid_credentials")

    if user.must_change_password:
        # No session at all: the only way forward is the ticket plus
        # change-password, then a normal login.
        ticket = mint_rotation_ticket(user.id)
        await audit.record(
            db,
            actor=user,
            action="auth.rotation_required",
            entity_type="user",
            entity_id=user.id,
            after={"email": user.email, "ip": ip},
        )
        await db.commit()
        raise Forbidden(
            "Password change required before signing in",
            code="password_change_required",
            extra={"rotation_ticket": ticket},
        )

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    token = new_session_token()
    db.add(
        SessionRow(
            token_hash=hash_token(token),
            user_id=user.id,
            expires_at=now + dt.timedelta(hours=settings.session_ttl_hours),
            ip=ip,
            user_agent=(request.headers.get("user-agent") or "")[:400] or None,
        )
    )
    await audit.record(
        db,
        actor=user,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        after={"email": user.email, "ip": ip},
    )
    await db.commit()
    return user, token


async def logout(db: AsyncSession, *, request: Request, user: User) -> None:
    """Revoke the presented session only (a rotation ticket never gets here)."""
    token = request.cookies.get(settings.session_cookie_name)
    row: SessionRow | None = None
    if token:
        result = await db.execute(
            select(SessionRow).where(SessionRow.token_hash == hash_token(token))
        )
        row = result.scalar_one_or_none()

    revoked_at = utcnow()
    was_live = row is not None and row.revoked_at is None
    if row is not None and was_live:
        row.revoked_at = revoked_at
    await audit.record(
        db,
        actor=user,
        action="auth.logout",
        entity_type="session",
        entity_id=row.id if row is not None else None,
        before={"revoked_at": None if was_live else revoked_at.isoformat()},
        after={"revoked_at": revoked_at.isoformat()},
    )
    await db.commit()


# --------------------------------------------------------- password change ---
async def _password_change_actor(
    db: AsyncSession, *, request: Request, rotation_ticket: str | None
) -> tuple[User, str | None]:
    """Resolve who is changing the password: a ticket, or a live session.

    Returns the user and the token hash of the acting session (``None`` for the
    ticket path, which must revoke every session).
    """
    if rotation_ticket:
        user = await db.get(User, decode_rotation_ticket(rotation_ticket))
        if user is None or not user.is_active or not user.must_change_password:
            # Single use in practice: once the flag is cleared the ticket is dead.
            raise _invalid_ticket()
        return user, None

    user = await get_current_user(request, db)
    token = request.cookies.get(settings.session_cookie_name)
    return user, hash_token(token) if token else None


async def change_password(
    db: AsyncSession,
    *,
    request: Request,
    current_password: str,
    new_password: str,
    rotation_ticket: str | None = None,
) -> None:
    """Change the password and kill every other session of that user."""
    ip = client_ip(request)
    user, keep_token_hash = await _password_change_actor(
        db, request=request, rotation_ticket=rotation_ticket
    )
    # Count only authenticated attempts: an anonymous caller must not be able
    # to exhaust the bucket and block the forced-rotation flow, but a bearer
    # ticket must still not be an unthrottled password oracle.
    check_login_rate_limit(ip, bucket="change-password")

    if not await to_thread.run_sync(verify_password, current_password, user.password_hash):
        # Audited: a wrong current password on a ticket is a password guess.
        await audit.record(
            db,
            actor=user,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id,
            after={
                "email": user.email,
                "reason": "invalid_current_password",
                "ip": ip,
            },
        )
        await db.commit()
        raise BadRequest("The current password is incorrect", code="invalid_current_password")
    # Length is enforced by ChangePasswordRequest (422); reuse can only be
    # checked here because it compares two fields.
    if new_password == current_password:
        raise ValidationFailed(
            "The new password must differ from the current one", code="password_reuse"
        )

    user.password_hash = await to_thread.run_sync(hash_password, new_password)
    user.must_change_password = False
    user.failed_attempts = 0
    user.locked_until = None
    revoked = await _revoke_sessions(db, user.id, keep_token_hash=keep_token_hash)
    await audit.record(
        db,
        actor=user,
        action="auth.password_changed",
        entity_type="user",
        entity_id=user.id,
        after={
            "email": user.email,
            "must_change_password": False,
            "revoked_sessions": revoked,
        },
    )
    await db.commit()
