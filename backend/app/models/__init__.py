"""Model registry.

Importing this module is what makes ``Base.metadata`` complete: every model
module is imported here once, so ``create_all`` and Alembic autogenerate see the
whole schema without a later feature editing a shared file.

The 14 stub modules below intentionally contain no mapped class yet — each later
feature adds its classes *inside its own module*, so the shared registry never
changes.
"""

from __future__ import annotations

from app.models import (
    audit_log,
    backup_run,
    document_sequence,
    enrollment,
    fee_schedule,
    grade,
    idempotency_key,
    ledger_entry,
    level,
    school_year,
    section,
    session,
    status_event,
    student,
    subject,
    teacher,
    user,
)

MODULES = (
    user,
    session,
    audit_log,
    school_year,
    level,
    section,
    subject,
    teacher,
    student,
    fee_schedule,
    enrollment,
    grade,
    status_event,
    ledger_entry,
    document_sequence,
    idempotency_key,
    backup_run,
)

__all__ = ["MODULES"]
