"""``document_sequences`` — the per-year counters behind gapless receipt numbers.

One row per ``(kind, school_year_id)`` with the **next** value to hand out. The
composite primary key is the whole point: there is no surrogate ``id``, so the
upsert in ``ledger_service`` is an ``INSERT ... ON CONFLICT(kind, school_year_id)
DO UPDATE`` and two concurrent payments can never read the same number. The
value is only read back inside the same ``BEGIN IMMEDIATE`` transaction that
increments it.

A rolled-back transaction may skip a value. That is deliberate and permitted:
the contract only forbids *reusing* a number, not skipping one.
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DocumentSequence(Base):
    """A monotonic counter scoped to one document kind and one school year."""

    __tablename__ = "document_sequences"

    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    school_year_id: Mapped[int] = mapped_column(ForeignKey("school_years.id"), primary_key=True)
    next_value: Mapped[int] = mapped_column(Integer, nullable=False)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<DocumentSequence kind={self.kind!r} year={self.school_year_id} "
            f"next={self.next_value}>"
        )
