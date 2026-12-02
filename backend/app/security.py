"""Argon2id password hashing and the opaque session cookie."""

from __future__ import annotations

import hashlib
import secrets

from fastapi import Response
from pwdlib import PasswordHash

from app.config import settings

SESSION_TOKEN_BYTES = 32

_password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Argon2id hash — the only form ever stored."""
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Constant-time verification; a malformed hash is a failed verify, not a 500."""
    try:
        return _password_hash.verify(password, password_hash)
    except Exception:  # noqa: BLE001 - any decode failure means "does not match"
        return False


def new_session_token() -> str:
    """A fresh opaque session token (never persisted as-is)."""
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_token(token: str) -> str:
    """sha256 hex digest stored in ``sessions.token_hash``."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def set_session_cookie(response: Response, token: str, ttl_hours: int) -> None:
    """Attach the HttpOnly session cookie (SameSite=Lax, path=/, secure per settings)."""
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=ttl_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.session_secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Expire the session cookie with the same attributes it was set with."""
    response.delete_cookie(
        key=settings.session_cookie_name,
        httponly=True,
        samesite="lax",
        secure=settings.session_secure,
        path="/",
    )
