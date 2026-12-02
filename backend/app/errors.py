"""Typed application errors rendered as RFC 7807 ``application/problem+json``.

The wire body is::

    {"type": ..., "title": ..., "status": ..., "detail": ..., "code": ...,
     "errors": [...], ...extra}

``code`` is the machine-readable discriminator every client branches on
(``stale_write``, ``already_enrolled``, ``password_change_required``, ...).
``extra`` lets a specific error carry protocol members such as
``retry_after_seconds`` or ``rotation_ticket``.
"""

from __future__ import annotations

from typing import Any

PROBLEM_JSON = "application/problem+json"
PROBLEM_TYPE_BASE = "https://school-system.local/errors"


class AppError(Exception):
    """Base class for every expected failure."""

    status_code: int = 500
    code: str = "internal_error"
    title: str = "Internal Server Error"

    def __init__(
        self,
        detail: str = "",
        *,
        status_code: int | None = None,
        code: str | None = None,
        title: str | None = None,
        errors: list[dict[str, Any]] | None = None,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code if status_code is not None else type(self).status_code
        self.code = code if code is not None else type(self).code
        self.title = title if title is not None else type(self).title
        self.detail = detail
        self.errors = errors
        self.extra = extra or {}
        self.headers = headers or {}
        super().__init__(self.detail or self.title)

    @property
    def type_uri(self) -> str:
        return f"{PROBLEM_TYPE_BASE}/{self.code}"

    def problem(self) -> dict[str, Any]:
        """The problem+json body for this error."""
        body: dict[str, Any] = {
            "type": self.type_uri,
            "title": self.title,
            "status": self.status_code,
            "detail": self.detail or self.title,
            "code": self.code,
        }
        if self.errors:
            body["errors"] = self.errors
        body.update(self.extra)
        return body


class BadRequest(AppError):
    status_code = 400
    code = "bad_request"
    title = "Bad Request"


class Unauthorized(AppError):
    status_code = 401
    code = "unauthorized"
    title = "Unauthorized"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"
    title = "Forbidden"


class NotFound(AppError):
    status_code = 404
    code = "not_found"
    title = "Not Found"


class Conflict(AppError):
    status_code = 409
    code = "conflict"
    title = "Conflict"


class StaleWrite(Conflict):
    code = "stale_write"
    title = "Stale Write"


class Locked(AppError):
    status_code = 423
    code = "locked"
    title = "Locked"


class ValidationFailed(AppError):
    status_code = 422
    code = "validation_failed"
    title = "Validation Failed"


class TooManyRequests(AppError):
    status_code = 429
    code = "too_many_requests"
    title = "Too Many Requests"


class InternalError(AppError):
    status_code = 500
    code = "internal_error"
    title = "Internal Server Error"
