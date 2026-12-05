"""F03 · users and role administration.

The administrator — an occasional operator, not a daily one — creates the
registrar and accounting accounts, assigns the one role each needs, and resets a
password without an email server.

Every test here drives the public HTTP contract except
``test_the_last_administrator_guard_refuses_a_non_administrator_caller``, which
proves the service-level guard that HTTP can never reach (see its docstring).
"""

from __future__ import annotations

import asyncio
import itertools

import pytest
from app.models.session import Session as SessionRow
from app.models.user import User
from app.security import verify_password
from app.services import auth_service
from sqlalchemy import select

from conftest import DEFAULT_PASSWORD

USERS_URL = "/api/v1/users"
ME_URL = "/api/v1/auth/me"
LOGIN_URL = "/api/v1/auth/login"
CHANGE_URL = "/api/v1/auth/change-password"

SUMMARY_KEYS = {
    "id",
    "email",
    "full_name",
    "role",
    "is_active",
    "must_change_password",
    "last_login_at",
    "created_at",
}

NEW_PASSWORD = "correct-horse-battery-staple"

_ip_sequence = itertools.count(201)
_email_sequence = itertools.count(1)


@pytest.fixture(autouse=True)
def _fresh_login_limiter():
    """The limiter is process-global; every test starts from an empty window."""
    auth_service.reset_login_rate_limit()
    yield
    auth_service.reset_login_rate_limit()


@pytest.fixture
async def web(client_factory):
    """A client from its own IP: the login limiter is per-IP and process-wide."""
    async with client_factory(ip=f"10.70.0.{next(_ip_sequence)}") as http:
        yield http


def unique_email(prefix: str = "person") -> str:
    return f"{prefix}{next(_email_sequence)}@example.com"


async def _admin(auth_client):
    return await auth_client("administrator")


async def _reload(session_factory, user_id: int) -> User:
    async with session_factory() as db:
        return await db.get(User, user_id)


async def _sessions(session_factory, user_id: int) -> list[SessionRow]:
    async with session_factory() as db:
        result = await db.execute(select(SessionRow).where(SessionRow.user_id == user_id))
        return list(result.scalars().all())


async def _user_by_email(session_factory, email: str) -> User:
    async with session_factory() as db:
        result = await db.execute(select(User).where(User.email == email))
        return result.scalar_one()


# ------------------------------------------------------------------ create ---
async def test_create_returns_the_user_envelope_and_a_temporary_password(
    auth_client, session_factory, audit_rows
):
    admin = await _admin(auth_client)
    payload = {
        "email": "New.Registrar@Example.com",
        "full_name": "  New Registrar  ",
        "role": "registrar",
    }

    response = await admin.post(USERS_URL, json=payload)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"user", "temporary_password"}
    password = body["temporary_password"]
    assert isinstance(password, str)
    # secrets.token_urlsafe(12) is 16 characters, above the 12-character policy floor.
    assert len(password) == 16

    user = body["user"]
    assert set(user) == SUMMARY_KEYS
    assert user["email"] == "new.registrar@example.com"
    assert user["full_name"] == "New Registrar"
    assert user["role"] == "registrar"
    assert user["is_active"] is True
    assert user["must_change_password"] is True
    assert user["last_login_at"] is None

    row = await _user_by_email(session_factory, "new.registrar@example.com")
    assert row.id == user["id"]
    assert row.password_hash != password
    assert verify_password(password, row.password_hash)

    created = [audit for audit in await audit_rows() if audit.action == "user.created"]
    assert len(created) == 1
    assert created[0].entity_id == row.id
    assert password not in (created[0].after_json or "")


async def test_created_user_must_rotate_before_signing_in(web, auth_client):
    admin = await _admin(auth_client)
    email = unique_email("rotate")
    created = await admin.post(
        USERS_URL, json={"email": email, "full_name": "Rotate Me", "role": "registrar"}
    )
    assert created.status_code == 201
    password = created.json()["temporary_password"]

    denied = await web.post(LOGIN_URL, json={"email": email, "password": password})

    assert denied.status_code == 403
    assert denied.json()["code"] == "password_change_required"
    assert not denied.cookies

    rotated = await web.post(
        CHANGE_URL,
        json={
            "current_password": password,
            "new_password": NEW_PASSWORD,
            "rotation_ticket": denied.json()["rotation_ticket"],
        },
    )
    assert rotated.status_code == 204

    allowed = await web.post(LOGIN_URL, json={"email": email, "password": NEW_PASSWORD})
    assert allowed.status_code == 200


async def test_duplicate_email_in_another_case_is_409(auth_client, session_factory):
    admin = await _admin(auth_client)
    email = unique_email("dup")
    first = await admin.post(
        USERS_URL, json={"email": email, "full_name": "Dup One", "role": "registrar"}
    )
    assert first.status_code == 201

    second = await admin.post(
        USERS_URL, json={"email": email.upper(), "full_name": "Dup Two", "role": "accounting"}
    )

    assert second.status_code == 409
    assert second.headers["content-type"].startswith("application/problem+json")
    assert second.json()["code"] == "email_already_exists"
    row = await _user_by_email(session_factory, email)
    assert row.role == "registrar"
    assert row.full_name == "Dup One"


@pytest.mark.parametrize(
    "override",
    [
        {"email": "not-an-email"},
        {"role": "teacher"},
        {"full_name": "   "},
    ],
)
async def test_invalid_role_and_weak_input_are_422(auth_client, override):
    admin = await _admin(auth_client)
    payload = {"email": unique_email("weak"), "full_name": "Weak Input", "role": "registrar"}
    payload.update(override)

    response = await admin.post(USERS_URL, json=payload)

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_create_with_a_missing_field_is_422(auth_client):
    admin = await _admin(auth_client)

    response = await admin.post(USERS_URL, json={"email": unique_email("missing")})

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")


# -------------------------------------------------------------------- list ---
async def test_list_returns_the_exact_user_summary_shape(auth_client):
    admin = await _admin(auth_client)

    response = await admin.get(USERS_URL)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total", "page", "page_size"}
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["total"] == len(body["items"])
    assert body["total"] >= 1
    for item in body["items"]:
        assert set(item) == SUMMARY_KEYS
        # SQLite hands back naive datetimes; the wire contract is UTC-aware.
        assert item["created_at"].endswith(("Z", "+00:00"))


async def test_last_login_at_is_utc_aware_on_the_wire(auth_client, user_factory, web):
    admin = await _admin(auth_client)
    target = await user_factory("registrar")
    login = await web.post(LOGIN_URL, json={"email": target.email, "password": DEFAULT_PASSWORD})
    assert login.status_code == 200

    listing = await admin.get(USERS_URL, params={"q": target.email})

    item = listing.json()["items"][0]
    assert item["last_login_at"].endswith(("Z", "+00:00"))
    assert item["created_at"].endswith(("Z", "+00:00"))


async def test_concurrent_duplicate_create_is_a_conflict_not_a_500(auth_client, session_factory):
    """The unique index, not the pre-check, decides a create race.

    The pre-check is separated from the insert by an Argon2 hash, so two
    in-flight creates of the same email can both pass it. The loser must get the
    contract's 409 problem+json, never an uncaught IntegrityError (500).
    """
    admin = await _admin(auth_client)
    payload = {"email": unique_email("race"), "full_name": "Race Winner", "role": "registrar"}

    first, second = await asyncio.gather(
        admin.post(USERS_URL, json=payload),
        admin.post(USERS_URL, json=payload),
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409]
    conflict = first if first.status_code == 409 else second
    assert conflict.headers["content-type"].startswith("application/problem+json")
    assert conflict.json()["code"] == "email_already_exists"

    row = await _user_by_email(session_factory, payload["email"])
    assert row.full_name == "Race Winner"


async def test_list_filters_by_q_role_and_is_active(auth_client, user_factory):
    admin = await _admin(auth_client)
    tag = next(_email_sequence)
    zoe = await user_factory(
        "registrar", email=f"zoe{tag}@example.com", full_name=f"Zoe Zulu {tag}"
    )
    amir = await user_factory(
        "accounting", email=f"amir{tag}@example.com", full_name=f"Amir Ali {tag}"
    )
    ivy = await user_factory(
        "registrar",
        email=f"ivy{tag}@example.com",
        full_name=f"Ivy Inactive {tag}",
        is_active=False,
    )

    async def ids(**params):
        response = await admin.get(USERS_URL, params=params)
        assert response.status_code == 200
        return [item["id"] for item in response.json()["items"]]

    assert await ids(q=f"zoe{tag}") == [zoe.id]
    assert await ids(q=f"ALI {tag}") == [amir.id]
    assert await ids(q=f"ivy{tag}") == [ivy.id]
    assert await ids(role="accounting", q=str(tag)) == [amir.id]
    assert await ids(is_active="false", q=str(tag)) == [ivy.id]
    assert await ids(q=f"nobody{tag}") == []


async def test_list_paginates_deterministically(auth_client, user_factory):
    admin = await _admin(auth_client)
    tag = next(_email_sequence)
    created = []
    for index in range(5):
        created.append(
            await user_factory(
                "registrar",
                email=f"pager{tag}-{index}@example.com",
                full_name=f"Pager Person {tag}",
            )
        )

    first = await admin.get(USERS_URL, params={"q": f"pager{tag}", "page": 1, "page_size": 2})
    body = first.json()
    assert body["total"] == 5
    assert body["page_size"] == 2
    assert [item["id"] for item in body["items"]] == [created[0].id, created[1].id]

    second = await admin.get(USERS_URL, params={"q": f"pager{tag}", "page": 2, "page_size": 2})
    third = await admin.get(USERS_URL, params={"q": f"pager{tag}", "page": 3, "page_size": 2})
    assert [item["id"] for item in second.json()["items"]] == [created[2].id, created[3].id]
    assert [item["id"] for item in third.json()["items"]] == [created[4].id]

    repeat = await admin.get(USERS_URL, params={"q": f"pager{tag}", "page": 1, "page_size": 2})
    assert repeat.json() == body
    assert "password_hash" not in first.text


# ------------------------------------------------------------------- patch ---
async def test_patch_updates_full_name_and_role_and_writes_one_audit_row(
    auth_client, user_factory, session_factory, audit_rows
):
    admin = await _admin(auth_client)
    target = await user_factory("registrar")
    before = len(await audit_rows())

    response = await admin.patch(
        f"{USERS_URL}/{target.id}", json={"full_name": "Renamed Person", "role": "accounting"}
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == SUMMARY_KEYS
    assert body["id"] == target.id
    assert body["full_name"] == "Renamed Person"
    assert body["role"] == "accounting"

    row = await _reload(session_factory, target.id)
    assert row.full_name == "Renamed Person"
    assert row.role == "accounting"

    new_rows = (await audit_rows())[before:]
    assert len(new_rows) == 1
    assert new_rows[0].action == "user.updated"
    assert new_rows[0].entity_id == target.id
    assert "registrar" in (new_rows[0].before_json or "")
    assert "accounting" in (new_rows[0].after_json or "")


async def test_patch_unknown_id_is_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.patch(f"{USERS_URL}/999999", json={"full_name": "Nobody"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "user_not_found"


async def test_administrator_cannot_deactivate_themselves(auth_client, session_factory):
    admin = await _admin(auth_client)
    me = await admin.get(ME_URL)
    admin_id = me.json()["id"]

    response = await admin.patch(f"{USERS_URL}/{admin_id}", json={"is_active": False})

    assert response.status_code == 409
    assert response.json()["code"] == "self_lockout"
    row = await _reload(session_factory, admin_id)
    assert row.is_active is True


async def test_administrator_cannot_change_their_own_role(auth_client, session_factory):
    admin = await _admin(auth_client)
    me = await admin.get(ME_URL)
    admin_id = me.json()["id"]

    response = await admin.patch(f"{USERS_URL}/{admin_id}", json={"role": "registrar"})

    assert response.status_code == 409
    assert response.json()["code"] == "self_lockout"
    row = await _reload(session_factory, admin_id)
    assert row.role == "administrator"


async def test_the_last_administrator_guard_refuses_a_non_administrator_caller(
    session_factory, user_factory
):
    """The last-administrator guard is unreachable over HTTP, and still load-bearing.

    ``PATCH /users/{id}`` can only be issued by an *active administrator*, so
    deactivating or demoting another administrator always leaves the actor
    alive, and demoting the actor themselves is refused earlier as
    ``self_lockout``. The guard therefore cannot be proven through the router;
    it is proven here at the service boundary, which is also what protects the
    concurrent mutual deactivation the feature file's Traps section calls out
    (two administrators deactivating each other in parallel). The single
    conditional ``UPDATE`` is what makes the second statement observe the
    first one's committed state instead of a stale count.
    """
    from app.services import user_service

    sole_admin = await user_factory("administrator")
    outsider = await user_factory("registrar")

    async with session_factory() as db:
        with pytest.raises(user_service.LastAdministrator):
            await user_service.set_active(
                db, actor=outsider, user_id=sole_admin.id, is_active=False
            )

    row = await _reload(session_factory, sole_admin.id)
    assert row.is_active is True
    assert row.role == "administrator"


# ------------------------------------------------------------------- reset ---
async def test_reset_password_returns_a_new_temporary_password_and_revokes_sessions(
    auth_client, user_factory, session_factory, audit_rows
):
    admin = await _admin(auth_client)
    target = await user_factory("registrar")
    live = await auth_client(user=target)
    assert (await live.get(ME_URL)).status_code == 200

    response = await admin.post(f"{USERS_URL}/{target.id}/reset-password")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"temporary_password"}
    password = body["temporary_password"]
    assert len(password) == 16

    row = await _reload(session_factory, target.id)
    assert row.must_change_password is True
    assert verify_password(password, row.password_hash)
    assert not verify_password(DEFAULT_PASSWORD, row.password_hash)

    assert (await live.get(ME_URL)).status_code == 401
    sessions = await _sessions(session_factory, target.id)
    assert sessions
    assert all(session.revoked_at is not None for session in sessions)

    resets = [audit for audit in await audit_rows() if audit.action == "user.password_reset"]
    assert len(resets) == 1
    assert resets[0].entity_id == target.id
    assert password not in (resets[0].after_json or "")


async def test_reset_password_unknown_id_is_404(auth_client):
    admin = await _admin(auth_client)

    response = await admin.post(f"{USERS_URL}/999999/reset-password")

    assert response.status_code == 404
    assert response.json()["code"] == "user_not_found"


async def test_deactivating_a_user_revokes_their_live_session(
    auth_client, user_factory, session_factory
):
    admin = await _admin(auth_client)
    target = await user_factory("registrar")
    live = await auth_client(user=target)
    assert (await live.get(ME_URL)).status_code == 200

    response = await admin.patch(f"{USERS_URL}/{target.id}", json={"is_active": False})

    assert response.status_code == 200
    assert response.json()["is_active"] is False

    denied = await live.get(ME_URL)
    assert denied.status_code == 401
    assert denied.json()["code"] in {"invalid_session", "inactive_account"}

    sessions = await _sessions(session_factory, target.id)
    assert sessions
    assert all(session.revoked_at is not None for session in sessions)


async def test_audit_rows_never_contain_a_password_or_a_hash(auth_client, audit_rows):
    admin = await _admin(auth_client)
    created = await admin.post(
        USERS_URL,
        json={"email": unique_email("audit"), "full_name": "Audited Person", "role": "registrar"},
    )
    body = created.json()
    target_id = body["user"]["id"]
    await admin.patch(f"{USERS_URL}/{target_id}", json={"full_name": "Audited Person II"})
    reset = await admin.post(f"{USERS_URL}/{target_id}/reset-password")

    rows = await audit_rows()
    actions = {row.action for row in rows}
    assert {"user.created", "user.updated", "user.password_reset"} <= actions
    joined = " ".join(f"{row.before_json or ''} {row.after_json or ''}" for row in rows)
    assert body["temporary_password"] not in joined
    assert reset.json()["temporary_password"] not in joined
    assert "$argon2" not in joined
