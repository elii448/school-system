"""``backup_runs`` — one row per backup attempt, the durability audit trail.

A backup that nobody can prove happened is not a backup. Every run therefore
gets a row *before* the archive is written (``running``) and is updated to
``success`` or ``failed`` afterwards; a failed run keeps its ``error`` so the
system page can show a silent failure instead of an empty history.

``table_counts_json`` records the per-table row counts **as they were inside the
archive**, not as they are in the live database afterwards, which is what makes
a restore verifiable.

No ``TimestampMixin``: the contract gives ``backup_runs`` a ``created_at`` but no
``updated_at``, and a backup row is a log entry rather than an editable record.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import CheckConstraint, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.config import utcnow
from app.database import Base

STATUS_VALUES: tuple[str, ...] = ("running", "success", "failed")
TRIGGER_VALUES: tuple[str, ...] = ("cli", "api")


class BackupRun(Base):
    __tablename__ = "backup_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'success', 'failed')",
            name="ck_backup_runs_status",
        ),
        CheckConstraint(
            "triggered_by IN ('cli', 'api')",
            name="ck_backup_runs_triggered_by",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    archive_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    table_counts_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    triggered_by: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<BackupRun id={self.id} status={self.status!r} trigger={self.triggered_by!r}>"
