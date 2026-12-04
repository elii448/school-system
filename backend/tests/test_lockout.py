"""F02 · account lockout and the per-IP login rate limit."""

from __future__ import annotations

import asyncio
import datetime as dt
import itertools

import pytest
from app.config import settings, utcnow
from app.models.user import User
from app.services import auth_service

from conftest import DEFAULT_PASSWORD

LOGIN_URL = "/api/v1/auth/login"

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
    async with client_factory(ip=f"10.61.0.{next(_ip_sequence)}") as http:
        yield http


async def login(http, email: str, password: str = DEFAULT_PASSWORD):
    return await http.post(LOGIN_URL, json={"email": email, "password": password})


async def _reload_user(session_factory, user_id: int) -> User:
    async with session_factory() as db:
        return await db.get(User, user_id)


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)


async def test_five_wrong_passwords_lock_the_account(web, user_factory, session_factory):
    user = await user_factory()

    for _ in range(4):
        response = await login(web, user.email, "wrong-password")
        assert response.status_code == 401

    fifth = await login(web, user.email, "wrong-password")

    assert fifth.status_code == 423
    body = fifth.json()
    assert body["code"] == "account_locked"
    assert body["retry_after_seconds"] > 0
    assert fifth.headers["content-type"].startswith("application/problem+json")

    stored = await _reload_user(session_factory, user.id)
    assert stored.locked_until is not None
    assert _aware(stored.locked_until) > utcnow()
    # The counter stays at the threshold while locked: a locked row reading
    # failed_attempts=0 would be indistinguishable from an administrative lock.
    assert stored.failed_attempts == settings.login_max_failures


async def test_correct_password_while_locked_is_still_423(web, user_factory):
    user = await user_factory()
    for _ in range(5):
        await login(web, user.email, "wrong-password")

    response = await login(web, user.email)  # the right password

    assert response.status_code == 423
    assert response.json()["retry_after_seconds"] > 0


async def test_lockout_expires_and_login_succeeds(web, user_factory, session_factory, freeze_time):
    user = await user_factory()
    start = utcnow()

    with freeze_time(start):
        for _ in range(5):
            await login(web, user.email, "wrong-password")
        assert (await login(web, user.email)).status_code == 423

    later = start + dt.timedelta(minutes=settings.login_lockout_minutes + 1)
    with freeze_time(later):
        # The first attempt after expiry opens a clean window instead of
        # immediately re-locking: a wrong password is a plain 401 and counts
        # as exactly one failure.
        fresh = await login(web, user.email, "still-wrong")
        assert fresh.status_code == 401
        stored = await _reload_user(session_factory, user.id)
        assert stored.failed_attempts == 1
        assert stored.locked_until is None

        response = await login(web, user.email)

    assert response.status_code == 200
    stored = await _reload_user(session_factory, user.id)
    assert stored.failed_attempts == 0
    assert stored.locked_until is None


async def test_failed_attempts_accrue_and_success_resets_them(web, user_factory, session_factory):
    user = await user_factory()

    for _ in range(4):
        assert (await login(web, user.email, "wrong-password")).status_code == 401
    stored = await _reload_user(session_factory, user.id)
    assert stored.failed_attempts == 4  # survives the rolled-back 401 responses

    assert (await login(web, user.email)).status_code == 200
    stored = await _reload_user(session_factory, user.id)
    assert stored.failed_attempts == 0


async def test_parallel_wrong_passwords_all_count(web, user_factory, session_factory):
    """The counter is serialised: a parallel burst must not lose increments."""
    user = await user_factory()

    responses = await asyncio.gather(
        login(web, user.email, "wrong-password"),
        login(web, user.email, "wrong-password"),
        login(web, user.email, "wrong-password"),
    )

    assert [response.status_code for response in responses] == [401, 401, 401]
    stored = await _reload_user(session_factory, user.id)
    assert stored.failed_attempts == 3


async def test_eleven_login_attempts_from_one_ip_are_rate_limited(client_factory):
    async with client_factory(ip="10.61.9.9") as http:
        for _ in range(10):
            response = await login(http, "nobody@example.com", "wrong-password")
            assert response.status_code == 401

        eleventh = await login(http, "nobody@example.com", "wrong-password")

    assert eleventh.status_code == 429
    assert eleventh.headers["content-type"].startswith("application/problem+json")
    body = eleventh.json()
    assert body["code"] == "too_many_requests"
    assert body["retry_after_seconds"] > 0


async def test_the_rate_limit_does_not_affect_another_ip(client_factory, user_factory):
    user = await user_factory()
    async with client_factory(ip="10.61.9.10") as throttled:
        for _ in range(11):
            await login(throttled, "nobody@example.com", "wrong-password")
        assert (await login(throttled, user.email)).status_code == 429

    async with client_factory(ip="10.61.9.11") as other:
        assert (await login(other, user.email)).status_code == 200
