"""Router registry.

``main.py`` iterates ``ROUTERS`` instead of naming each module, so a feature that
needs a new sub-router (F11 adds ``/ledger/students/{id}/...``) changes only its
own router module — never the app factory.
"""

from __future__ import annotations

from types import ModuleType

from app.routers import (
    auth,
    enrollments,
    fee_schedules,
    grades,
    ledger,
    levels,
    reports,
    school_years,
    sections,
    status_events,
    students,
    subjects,
    system,
    teachers,
    transcripts,
    users,
)

# (module, path prefix under /api/v1, OpenAPI tag)
ROUTERS: tuple[tuple[ModuleType, str, str], ...] = (
    (auth, "/auth", "auth"),
    (users, "/users", "users"),
    (school_years, "/school-years", "school-years"),
    (levels, "/levels", "levels"),
    (sections, "/sections", "sections"),
    (subjects, "/subjects", "subjects"),
    (teachers, "/teachers", "teachers"),
    (fee_schedules, "/fee-schedules", "fee-schedules"),
    (students, "/students", "students"),
    (enrollments, "/enrollments", "enrollments"),
    (grades, "/grades", "grades"),
    (status_events, "/status-events", "status-events"),
    (ledger, "/ledger", "ledger"),
    (reports, "/reports", "reports"),
    (transcripts, "/transcripts", "transcripts"),
    (system, "/system", "system"),
)

__all__ = ["ROUTERS"]
