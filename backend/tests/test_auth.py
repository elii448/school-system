"""F02 · login, sessions, lockout wiring and the forced password rotation."""

from __future__ import annotations

import base64
import datetime as dt
import itertools
import json

import pytest
from app.config import settings, utcnow
from app.models.session import Session as SessionRow
from app.models.user import User
from app.security import hash_token
from app.services import auth_service
from sqlalchemy import select

from conftest import DEFAULT_PASSWORD

LOGIN_URL = "/api/v1/auth/login"
LOGOUT_URL = "/api/v1/auth/logout"
ME_URL = "/api/v1/auth/me"
CHANGE_URL = "/api/v1/auth/change-password"

# The policy floor for a *new* password is 12 characters; DEFAULT_PASSWORD is 9.
NEW_PASSWORD = "correct-horse-battery-staple"
SHORT_PASSWORD = "short-pass"
SECOND_NEW_PASSWORD = "another-long-password-1"

_ip_sequence = itertools.count(101)


@pytest.fixture(autouse=True)
def _fresh_login_limiter():
    """The limiter is process-global; every test starts from an empty window."""
    auth_service.reset_login_rate_limit()
    yield
    auth_service.reset_login_rate_limit()


@pytest.fixture
async def web(client_factory):
    """A client from its own IP: the login limiter is per-IP and process-wide."""
    async with client_factory(ip=f"10.60.0.{next(_ip_sequence)}") as http:
        yield http


async def login(http, email: str, password: str = DEFAULT_PASSWORD):
    return await http.post(LOGIN_URL, json={"email": email, "password": password})


async def change(http, *, current: str, new: str, ticket: str | None = None):
    body = {"current_password": current, "new_password": new}
    if ticket is not None:
        body["rotation_ticket"] = ticket
    return await http.post(CHANGE_URL, json=body)


async def _session_rows(session_factory, user_id: int) -> list[SessionRow]:
    async with session_factory() as db:
        result = await db.execute(select(SessionRow).where(SessionRow.user_id == user_id))
        return list(result.scalars().all())


async def _reload_user(session_factory, user_id: int) -> User:
    async with session_factory() as db:
        return await db.get(User, user_id)


async def test_login_sets_the_session_cookie_and_returns_the_user_envelope(
    web, user_factory, session_factory
):
    user = await user_factory("registrar", full_name="Registrar One")

    response = await login(web, user.email)

    assert response.status_code == 200
    assert response.json() == {
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": "Registrar One",
            "role": "registrar",
            "must_change_password": False,
        }
    }

    token = web.cookies.get(settings.session_cookie_name)
    assert token
    set_cookie = response.headers["set-cookie"].lower()
    assert settings.session_cookie_name in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    rows = await _session_rows(session_factory, user.id)
    assert len(rows) == 1
    assert rows[0].token_hash != token  # only the digest is ever stored
    assert len(rows[0].token_hash) == 64
    assert rows[0].revoked_at is None


async def test_me_returns_the_authenticated_user(web, user_factory):
    user = await user_factory("accounting", full_name="Accounting One")
    await login(web, user.email)

    response = await web.get(ME_URL)

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == user.id
    assert body["email"] == user.email
    assert body["full_name"] == "Accounting One"
    assert body["role"] == "accounting"
    assert body["must_change_password"] is False
    assert isinstance(body["last_login_at"], str)
    assert "password_hash" not in response.text.lower()
    assert "argon2" not in response.text.lower()


async def test_me_without_a_cookie_is_401(web):
    response = await web.get(ME_URL)

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "not_authenticated"


async def test_unknown_email_and_wrong_password_are_indistinguishable(web, user_factory):
    user = await user_factory()

    unknown = await login(web, "ghost@example.com")
    wrong = await login(web, user.email, "not-the-password")

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    assert unknown.json()["code"] == "invalid_credentials"
    assert unknown.headers["content-type"].startswith("application/problem+json")


async def test_inactive_user_is_forbidden_and_gets_no_cookie(web, user_factory):
    user = await user_factory(is_active=False)

    response = await login(web, user.email)

    assert response.status_code == 403
    assert response.json()["code"] == "account_inactive"
    assert "set-cookie" not in response.headers
    assert web.cookies.get(settings.session_cookie_name) is None


async def test_logout_revokes_only_the_presented_session(
    web, user_factory, auth_client, session_factory
):
    user = await user_factory()
    await login(web, user.email)
    token = web.cookies.get(settings.session_cookie_name)
    assert token
    other = await auth_client(user=user)
    assert (await other.get(ME_URL)).status_code == 200

    response = await web.post(LOGOUT_URL)

    assert response.status_code == 204
    assert response.content == b""
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert web.cookies.get(settings.session_cookie_name) is None
    assert (await web.get(ME_URL)).status_code == 401
    assert (await other.get(ME_URL)).status_code == 200

    rows = await _session_rows(session_factory, user.id)
    assert len(rows) == 2
    revoked = [row for row in rows if row.revoked_at is not None]
    assert len(revoked) == 1
    assert revoked[0].token_hash == hash_token(token)


async def test_must_change_password_login_returns_a_ticket_and_no_cookie(
    web, user_factory, session_factory, audit_rows
):
    user = await user_factory(must_change_password=True)

    response = await login(web, user.email)

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "password_change_required"
    assert body["rotation_ticket"]
    assert "set-cookie" not in response.headers
    assert web.cookies.get(settings.session_cookie_name) is None
    assert await _session_rows(session_factory, user.id) == []
    assert "auth.rotation_required" in [row.action for row in await audit_rows()]


async def test_change_password_with_ticket_then_login_with_new_password(
    web, user_factory, session_factory
):
    user = await user_factory(must_change_password=True)
    ticket = (await login(web, user.email)).json()["rotation_ticket"]

    response = await change(web, current=DEFAULT_PASSWORD, new=NEW_PASSWORD, ticket=ticket)

    assert response.status_code == 204
    assert (await _reload_user(session_factory, user.id)).must_change_password is False
    assert (await login(web, user.email, NEW_PASSWORD)).status_code == 200
    assert (await login(web, user.email, DEFAULT_PASSWORD)).status_code == 401


async def test_change_password_via_session_revokes_other_sessions(
    auth_client, user_factory, session_factory
):
    user = await user_factory()
    first = await auth_client(user=user)
    second = await auth_client(user=user)

    response = await change(first, current=DEFAULT_PASSWORD, new=NEW_PASSWORD)

    assert response.status_code == 204
    assert (await first.get(ME_URL)).status_code == 200
    assert (await second.get(ME_URL)).status_code == 401

    rows = await _session_rows(session_factory, user.id)
    assert len(rows) == 2
    assert sum(1 for row in rows if row.revoked_at is not None) == 1


async def test_new_password_shorter_than_twelve_characters_is_422(auth_client, user_factory):
    user = await user_factory()
    http = await auth_client(user=user)

    response = await change(http, current=DEFAULT_PASSWORD, new=SHORT_PASSWORD)

    assert response.status_code == 422


async def test_new_password_equal_to_the_current_one_is_422(auth_client, user_factory):
    user = await user_factory(password=NEW_PASSWORD)
    http = await auth_client(user=user)

    response = await change(http, current=NEW_PASSWORD, new=NEW_PASSWORD)

    assert response.status_code == 422
    assert response.json()["code"] == "password_reuse"


async def test_wrong_current_password_is_400_and_audited(auth_client, user_factory, audit_rows):
    user = await user_factory()
    http = await auth_client(user=user)

    response = await change(http, current="not-my-password", new=NEW_PASSWORD)

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_current_password"
    failed = [row for row in await audit_rows() if row.action == "auth.login_failed"]
    assert failed
    assert "invalid_current_password" in (failed[-1].after_json or "")


async def test_a_rotation_ticket_cannot_be_replayed(web, user_factory):
    user = await user_factory(must_change_password=True)
    ticket = (await login(web, user.email)).json()["rotation_ticket"]

    assert (
        await change(web, current=DEFAULT_PASSWORD, new=NEW_PASSWORD, ticket=ticket)
    ).status_code == 204

    replay = await change(web, current=NEW_PASSWORD, new=SECOND_NEW_PASSWORD, ticket=ticket)

    assert replay.status_code == 401
    assert replay.json()["code"] == "invalid_rotation_ticket"


async def test_an_expired_rotation_ticket_is_rejected(web, user_factory, freeze_time):
    user = await user_factory(must_change_password=True)
    start = utcnow()
    with freeze_time(start):
        ticket = (await login(web, user.email)).json()["rotation_ticket"]

    later = start + dt.timedelta(seconds=auth_service.ROTATION_TICKET_TTL_SECONDS + 1)
    with freeze_time(later):
        response = await change(web, current=DEFAULT_PASSWORD, new=NEW_PASSWORD, ticket=ticket)

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_rotation_ticket"


async def test_a_tampered_rotation_ticket_is_rejected(web, user_factory):
    user = await user_factory(must_change_password=True)
    ticket = (await login(web, user.email)).json()["rotation_ticket"]
    payload, signature = ticket.split(".", 1)

    # Re-encode a valid payload with a different uid but keep the old
    # signature, so only the HMAC comparison can reject the ticket.
    raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    claims = json.loads(raw)
    claims["uid"] = int(claims["uid"]) + 1
    forged_payload = (
        base64.urlsafe_b64encode(
            json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        .rstrip(b"=")
        .decode("ascii")
    )

    response = await change(
        web,
        current=DEFAULT_PASSWORD,
        new=NEW_PASSWORD,
        ticket=f"{forged_payload}.{signature}",
    )

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_rotation_ticket"


async def test_a_rotation_ticket_is_not_a_session_cookie(anon_client, web, user_factory):
    user = await user_factory(must_change_password=True)
    ticket = (await login(web, user.email)).json()["rotation_ticket"]

    anon_client.cookies.set(settings.session_cookie_name, ticket)
    response = await anon_client.post(LOGOUT_URL)

    assert response.status_code == 401


async def test_audit_rows_cover_login_logout_and_failure_without_secrets(
    web, user_factory, audit_rows
):
    user = await user_factory()
    await login(web, user.email)
    token = web.cookies.get(settings.session_cookie_name)
    assert token
    await web.post(LOGOUT_URL)
    await login(web, user.email, "wrong-password")

    rows = await audit_rows()
    actions = {row.action for row in rows}
    assert {"auth.login", "auth.logout", "auth.login_failed"} <= actions

    blob = " ".join(f"{row.before_json or ''} {row.after_json or ''}" for row in rows)
    assert DEFAULT_PASSWORD not in blob
    assert NEW_PASSWORD not in blob
    assert token not in blob
    assert "$argon2" not in blob
