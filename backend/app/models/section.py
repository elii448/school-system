"""``sections`` — the placement the registrar picks on enrollment day.

A section belongs to exactly one ``(school_year_id, level_id)`` pair. F06 owns
``school_years`` and lands in the same wave, so there is deliberately no foreign
key on that column here: a same-wave FK would make this feature's tests fail
before F06 exists. FK to school_years is enforced at the application layer; add
the constraint in a later migration once both waves are merged.

``level_id`` *is* a real foreign key — levels ship in this same feature. The
composite UNIQUE is ``(level_id, school_year_id, name)``: names are unique per
year and level, not globally, and a section is reused across years only by
creating a new row. Nothing is ever hard-deleted because enrollments reference
it; deactivation is ``is_active = false``.
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin


class Section(TimestampMixin, Base):
    __tablename__ = "sections"
    __table_args__ = (
        UniqueConstraint(
            "level_id",
            "school_year_id",
            "name",
            name="uq_sections_level_year_name",
        ),
        CheckConstraint("capacity IS NULL OR capacity > 0", name="ck_sections_capacity"),
        Index("ix_sections_year", "school_year_id"),
        Index("ix_sections_year_level", "school_year_id", "level_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    school_year_id: Mapped[int] = mapped_column(Integer, nullable=False)
    level_id: Mapped[int] = mapped_column(ForeignKey("levels.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # NULL means "no capacity recorded" (unbounded), which is why 0 is rejected.
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("1")
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Section id={self.id} name={self.name!r} year={self.school_year_id}>"
