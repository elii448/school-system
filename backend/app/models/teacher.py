"""``teachers`` — master data for teaching staff, never a login account.

A teacher row carries an employment number and a name. It deliberately has no
``password_hash``, no ``email``, no ``role`` and no ``user_id``: the three staff
logins live in ``users``, and a teacher is data rather than a principal. Adding
any of those "for convenience" would reintroduce a credential path the contract
forbids.

``employee_no`` collates ``NOCASE`` so the unique index is the case-insensitive
arbiter of uniqueness — the same device ``users.email`` uses. The database, not
the pre-check query, decides a concurrent create.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin


class Teacher(TimestampMixin, Base):
    __tablename__ = "teachers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # COLLATE NOCASE makes uniqueness case-insensitive; the unique index arbitrates races.
    employee_no: Mapped[str] = mapped_column(
        String(32, collation="NOCASE"), nullable=False, unique=True
    )
    first_name: Mapped[str] = mapped_column(String(120), nullable=False)
    last_name: Mapped[str] = mapped_column(String(120), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("1")
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Teacher id={self.id} employee_no={self.employee_no!r}>"
