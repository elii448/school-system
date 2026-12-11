"""Request/response contracts for ``/api/v1/system``.

Two shapes only: the status snapshot the system page renders and one backup-run
row. The history endpoint reuses ``Page`` from ``app.pagination``; nothing here
adds a field beyond the contract's key list.

SQLite hands the ORM a naive value even for ``DateTime(timezone=True)``, so both
datetime-bearing models attach UTC explicitly. Without the validator, the same
feature would publish ``+00:00`` on the status but a bare local-looking string
on every history row, and the Next client would render history eight hours off
in ``Asia/Manila``.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, field_validator

from app.schemas.common import ORMBase


def _to_utc(value: dt.datetime | None) -> dt.datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC)


class BackupRunSummary(ORMBase):
    """One backup attempt, exactly the nine columns the contract exposes."""

    id: int
    started_at: dt.datetime
    finished_at: dt.datetime | None
    status: Literal["running", "success", "failed"]
    archive_path: str | None
    size_bytes: int | None
    sha256: str | None
    triggered_by: Literal["cli", "api"]
    error: str | None

    @field_validator("started_at", "finished_at")
    @classmethod
    def _utc(cls, value: dt.datetime | None) -> dt.datetime | None:
        return _to_utc(value)


class SystemStatus(BaseModel):
    """The system page's single read: version, location, durability state."""

    app_version: str
    database_path: str
    last_backup_at: dt.datetime | None
    last_backup_age_hours: float | None
    is_stale: bool
    backup_count: int
    currency: str

    @field_validator("last_backup_at")
    @classmethod
    def _utc(cls, value: dt.datetime | None) -> dt.datetime | None:
        return _to_utc(value)
