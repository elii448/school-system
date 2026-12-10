"""``subjects`` — the school's global catalogue of teachable subjects.

A subject is not scoped to a level: curriculum mapping (which subject is taught
at which level) is deliberately deferred to a later feature, so this table
carries only its own identity. ``code`` is the human key and is kept unique
**case-insensitively** by a ``NOCASE`` collation on the column, which is also
what makes the pre-check select in the service case-insensitive; the unique
index remains the arbiter of a concurrent create.

``description`` is nullable ``TEXT`` with no length cap: the contract sets none
and SQLite ignores one anyway.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin


class Subject(TimestampMixin, Base):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # UNIQUE COLLATE NOCASE, exactly like ``users.email`` (trap #6): the display
    # case is preserved, the uniqueness is not.
    code: Mapped[str] = mapped_column(String(32, collation="NOCASE"), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("1")
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Subject id={self.id} code={self.code!r} name={self.name!r}>"
