"""``/health`` must answer without a session, on both mounts."""

from __future__ import annotations

import datetime as dt

from app.config import settings


async def test_health_returns_ok_without_a_session(client) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "version", "time"}
    assert body["status"] == "ok"
    assert body["version"] == settings.app_version
    # ISO-8601 and parseable, not a bare string.
    assert "T" in body["time"]
    dt.datetime.fromisoformat(body["time"])


async def test_health_is_also_mounted_under_api_v1(client) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_health_needs_no_cookie(anon_client) -> None:
    response = await anon_client.get("/health")

    assert response.status_code == 200
    assert settings.session_cookie_name not in response.cookies


async def test_health_echoes_a_request_id(client) -> None:
    response = await client.get("/health", headers={"X-Request-ID": "req-42"})

    assert response.headers["X-Request-ID"] == "req-42"
