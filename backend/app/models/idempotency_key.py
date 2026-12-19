"""``idempotency_keys`` — the stored response that a retried post must replay.

The client supplies the ``Idempotency-Key`` header; this row remembers the hash
of the request body and the exact response body that was returned. A retry with
the same key and the same hash is answered from this row without creating a
second ledger entry; the same key with a different hash is a 409.

The row is written in the same transaction as the entry it describes, so a
crash between the two cannot leave a replay pointing at a posting that does not
exist. ``endpoint`` records the provenance of the key for future diagnostic use;
lookups are by key alone, as the contract specifies.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import DateTime, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.config import utcnow
from app.database import Base


class IdempotencyKey(Base):
    """One remembered request/response pair, keyed by the client's header."""

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<IdempotencyKey key={self.key!r} status={self.status_code}>"
