"""``levels`` — one rung of the school's progression, from Kinder to tertiary.

A level carries the tuition rate (F08) and the passing grade (F13), so its
identity is a name, a short code and a unique progression ``ordinal``. ``stage``
is the coarse band reports group levels by; it is a CHECK, not a lookup table,
because the three values are fixed by the PRD.

``passing_grade`` is ``NUMERIC(5, 2)`` rather than the contract's ``NUMERIC(4, 2)``:
``(4, 2)`` cannot hold ``100.00``, which the 0-100 validation allows. SQLite does
not enforce precision, but the migrated schema would.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin

STAGE_VALUES: tuple[str, ...] = ("primary", "secondary", "tertiary")
DEFAULT_PASSING_GRADE = Decimal("75.00")


class Level(TimestampMixin, Base):
    __tablename__ = "levels"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('primary', 'secondary', 'tertiary')",
            name="ck_levels_stage",
        ),
        CheckConstraint("ordinal >= 0", name="ck_levels_ordinal"),
        CheckConstraint(
            "passing_grade >= 0 AND passing_grade <= 100",
            name="ck_levels_passing_grade",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    stage: Mapped[str] = mapped_column(String(20), nullable=False)
    # Progression order, e.g. Kinder=0, Grade 1=1. UNIQUE: two levels cannot share a rung.
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    passing_grade: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=DEFAULT_PASSING_GRADE,
        server_default=text("75.00"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("1")
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Level id={self.id} name={self.name!r} ordinal={self.ordinal}>"
