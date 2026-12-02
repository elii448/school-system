"""Kernel contract tests: errors, pagination, money, RBAC, audit, hashing."""

from __future__ import annotations

import pytest
from app.audit import record
from app.config import settings, utcnow
from app.dependencies import require_role
from app.errors import PROBLEM_JSON, NotFound
from app.models.session import Session as SessionRow
from app.models.user import User
from app.money import format_minor
from app.pagination import MAX_PAGE_SIZE, Page, paginate
from app.security import hash_password, hash_token, new_session_token, verify_password
from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def probe_app(app):
    """Register guarded probe routes on the test app only.

    Every probe carries a ``require_role`` dependency so a later feature that
    sweeps ``app.routes`` for unguarded routes does not trip over this artifact.
    """

    @app.get("/api/v1/_probe/admin", dependencies=[Depends(require_role("administrator"))])
    async def _admin_probe() -> dict[str, bool]:
        return {"ok": True}

    @app.get(
        "/api/v1/_probe/missing",
        dependencies=[Depends(require_role("administrator", "registrar", "accounting"))],
    )
    async def _missing_probe() -> None:
        raise NotFound("Student 42 not found", code="student_not_found")

    return app


async def test_not_found_renders_problem_json(probe_app, auth_client) -> None:
    http = await auth_client("administrator")
    response = await http.get("/api/v1/_probe/missing")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith(PROBLEM_JSON)
    body = response.json()
    assert body["status"] == 404
    assert body["code"] == "student_not_found"
    assert body["detail"] == "Student 42 not found"
    assert body["title"]
    assert body["type"].startswith("https://")


async def test_require_role_rejects_the_wrong_role(probe_app, auth_client) -> None:
    http = await auth_client("registrar")
    response = await http.get("/api/v1/_probe/admin")

    assert response.status_code == 403
    assert response.headers["content-type"].startswith(PROBLEM_JSON)
    assert response.json()["code"] == "role_not_allowed"


async def test_require_role_rejects_a_missing_cookie(probe_app, anon_client) -> None:
    response = await anon_client.get("/api/v1/_probe/admin")

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


async def test_require_role_admits_the_right_role(probe_app, auth_client) -> None:
    http = await auth_client("administrator")
    response = await http.get("/api/v1/_probe/admin")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


async def test_revoked_session_is_rejected(probe_app, client_factory, session_factory) -> None:
    token = new_session_token()
    async with session_factory() as db_session:
        user = User(
            email="revoked@example.com",
            full_name="Revoked User",
            role="administrator",
            password_hash=hash_password("secret123"),
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        db_session.add(
            SessionRow(
                token_hash=hash_token(token),
                user_id=user.id,
                expires_at=utcnow(),
                revoked_at=utcnow(),
            )
        )
        await db_session.commit()

    http = client_factory()
    http.cookies.set(settings.session_cookie_name, token)
    try:
        response = await http.get("/api/v1/_probe/admin")
    finally:
        await http.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_session"


async def test_paginate_returns_the_envelope_with_deterministic_order(
    session, user_factory
) -> None:
    for _ in range(5):
        await user_factory("registrar")

    first = await paginate(session, select(User), 1, 2)
    assert isinstance(first, Page)
    assert set(first.model_dump()) == {"items", "total", "page", "page_size"}
    assert first.total == 5
    assert first.page == 1
    assert first.page_size == 2
    assert [row.id for row in first.items] == sorted(row.id for row in first.items)

    second = await paginate(session, select(User), 2, 2)
    third = await paginate(session, select(User), 3, 2)
    seen = [row.id for row in first.items + second.items + third.items]
    assert seen == sorted(seen), "pages must be stable and non-overlapping"
    assert len(seen) == 5


async def test_paginate_rejects_an_oversized_page_size(session) -> None:
    with pytest.raises(ValueError):
        await paginate(session, select(User), 1, MAX_PAGE_SIZE + 1)


async def test_paginate_rejects_page_zero(session) -> None:
    with pytest.raises(ValueError):
        await paginate(session, select(User), 0, 20)


def test_format_minor_renders_pesos() -> None:
    assert format_minor(123450) == "\u20b11,234.50"
    assert format_minor(0) == "\u20b10.00"
    assert format_minor(5) == "\u20b10.05"
    assert format_minor(-123450) == "-\u20b11,234.50"


async def test_audit_record_writes_actor_and_entity_ids(session, user_factory, audit_rows) -> None:
    actor = await user_factory("administrator")

    await record(
        session,
        actor=actor,
        action="student.create",
        entity_type="student",
        entity_id=7,
        after={"student_no": "S-001"},
    )
    await session.commit()

    rows = await audit_rows(session)
    assert len(rows) == 1
    assert rows[0].actor_user_id == actor.id
    assert rows[0].entity_type == "student"
    assert rows[0].entity_id == 7
    assert rows[0].action == "student.create"
    assert "S-001" in (rows[0].after_json or "")


async def test_audit_record_allows_a_missing_actor(session, audit_rows) -> None:
    await record(
        session, actor=None, action="auth.login_failed", entity_type="user", entity_id=None
    )
    await session.commit()

    rows = await audit_rows(session)
    assert len(rows) == 1
    assert rows[0].actor_user_id is None


def test_argon2_hash_verifies_and_rejects() -> None:
    hashed = hash_password("correct horse battery staple")

    assert hashed.startswith("$argon2")
    assert verify_password("correct horse battery staple", hashed) is True
    assert verify_password("wrong password", hashed) is False
    assert verify_password("anything", "not-a-hash") is False


async def test_user_email_uniqueness_is_case_insensitive(session, user_factory) -> None:
    existing = await user_factory("registrar", email="Registrar@Example.com")

    session.add(
        User(
            email=existing.email.upper(),
            full_name="Duplicate",
            role="registrar",
            password_hash=hash_password("secret123"),
        )
    )
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()
