"""Append-only audit trail.

``record`` never raises for un-serialisable values: an audit row that loses a
payload is better than a mutation that fails after it was validated.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import utcnow


def _jsonable(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return json.dumps(value, default=str, sort_keys=True)
    except (TypeError, ValueError):
        return json.dumps({"_unserializable": repr(value)}, sort_keys=True)


async def record(
    db: AsyncSession,
    *,
    actor: Any | None,
    action: str,
    entity_type: str,
    entity_id: int | None,
    before: Any = None,
    after: Any = None,
) -> None:
    """Insert one audit row in the caller's transaction.

    Imported lazily so ``app.audit`` stays importable while the model layer is
    still being bootstrapped (the model module imports ``app.database``).
    """
    from app.models.audit_log import AuditLog

    row = AuditLog(
        actor_user_id=getattr(actor, "id", None),
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_json=_jsonable(before),
        after_json=_jsonable(after),
        ip=None,
        created_at=utcnow(),
    )
    db.add(row)
    await db.flush()
