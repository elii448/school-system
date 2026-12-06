"""F03 · the wave-1 RBAC baseline matrix.

One explicit table for the routes that exist at this wave, one assertion per
cell. F23 completes this matrix for every later route; this file deliberately
enumerates only routes that already exist — do not pre-declare routes that do
not.

``assert_role_guard`` walks the *flattened* route table via
``app.routing.iter_api_routes`` rather than ``app.routes``: amendment A01-F03
records that Starlette 1.10 keeps ``include_router`` as a lazy
``_IncludedRouter`` node, so ``app.routes`` contains no feature routes at all.

The allowlist below is path-based (amendment A01-F03) and holds only documented
public paths. ``/api/v1/auth/me`` and ``/api/v1/auth/logout`` are deliberately
*not* exempt: they already carry ``get_current_user``, so exempting them would
only weaken the sweep. ``/health`` and ``/docs/oauth2-redirect`` live outside
``/api/v1`` and are therefore out of scope.
"""

from __future__ import annotations

import itertools

import pytest
from app.routing import ApiRoute, iter_api_routes

USERS_URL = "/api/v1/users"
LOGIN_URL = "/api/v1/auth/login"
ME_URL = "/api/v1/auth/me"
HEALTH_URL = "/health"

MEMBER_ROLES = ("administrator", "registrar", "accounting")
ALL_ROLES = (*MEMBER_ROLES, "anonymous")

# Paths that are allowed to carry no app.dependencies *guard*.
PUBLIC_PATHS = frozenset(
    {
        "/api/v1/health",
        "/api/v1/openapi.json",
        "/api/v1/docs",
        "/api/v1/auth/login",
        "/api/v1/auth/change-password",
    }
)

# The six public paths documented by the feature file, plus the framework's
# generated docs route added by amendment A01-F03.
DOCUMENTED_PUBLIC_PATHS = frozenset(
    {
        "/api/v1/health",
        "/api/v1/openapi.json",
        "/api/v1/docs",
        "/api/v1/auth/login",
        "/api/v1/auth/me",
        "/api/v1/auth/logout",
        "/api/v1/auth/change-password",
    }
)

# The feature file's table: route, method, expected status per role.
ROWS: tuple[tuple[str, str, str, dict[str, tuple[int, ...]]], ...] = (
    ("health", "GET", HEALTH_URL, dict.fromkeys(ALL_ROLES, (200,))),
    ("login", "POST", LOGIN_URL, {"anonymous": (200, 401)}),
    ("me", "GET", ME_URL, {**dict.fromkeys(MEMBER_ROLES, (200,)), "anonymous": (401,)}),
    (
        "list_users",
        "GET",
        USERS_URL,
        {"administrator": (200,), "registrar": (403,), "accounting": (403,), "anonymous": (401,)},
    ),
    (
        "create_user",
        "POST",
        USERS_URL,
        {"administrator": (201,), "registrar": (403,), "accounting": (403,), "anonymous": (401,)},
    ),
    (
        "patch_user",
        "PATCH",
        f"{USERS_URL}/{{user_id}}",
        {"administrator": (200,), "registrar": (403,), "accounting": (403,), "anonymous": (401,)},
    ),
    (
        "reset_password",
        "POST",
        f"{USERS_URL}/{{user_id}}/reset-password",
        {"administrator": (200,), "registrar": (403,), "accounting": (403,), "anonymous": (401,)},
    ),
)

MATRIX = tuple(
    (name, method, path, role, statuses)
    for name, method, path, expectations in ROWS
    for role, statuses in expectations.items()
)

_email_sequence = itertools.count(1)


async def _call(http, method: str, path: str, *, target_id: int | None) -> object:
    """Issue the matrix request for one cell."""
    if path == LOGIN_URL:
        # Wrong credentials: the only anonymous outcome the table fixes is 200/401.
        return await http.post(path, json={"email": "nobody@example.com", "password": "not-it"})
    url = path.format(user_id=target_id) if target_id is not None else path
    if method == "GET":
        return await http.get(url)
    if method == "PATCH":
        return await http.patch(url, json={"full_name": "Matrix Rename"})
    if path == USERS_URL:
        email = f"matrix{next(_email_sequence)}@example.com"
        return await http.post(
            url, json={"email": email, "full_name": "Matrix Created", "role": "registrar"}
        )
    return await http.post(url)


@pytest.mark.parametrize(
    ("name", "method", "path", "role", "expected"),
    MATRIX,
    ids=[f"{name}-{role}" for name, _method, _path, role, _statuses in MATRIX],
)
async def test_role_matrix(
    name, method, path, role, expected, auth_client, anon_client, user_factory
):
    target_id = None
    if "{user_id}" in path:
        target_id = (await user_factory("registrar")).id

    http = anon_client if role == "anonymous" else await auth_client(role)
    response = await _call(http, method, path, target_id=target_id)

    assert response.status_code in expected, f"{name} as {role}: {response.text}"
    if response.status_code >= 400:
        assert response.headers["content-type"].startswith("application/problem+json")


def assert_role_guard(route: ApiRoute) -> None:
    """A protected route must carry an auth gate originating from app.dependencies.

    ``get_db`` also originates there but is present on every database-backed
    route, so it is excluded: a check that accepts it proves nothing.
    """
    originating = [
        call
        for call in route.dependency_calls
        if getattr(call, "__module__", "") == "app.dependencies"
    ]
    assert originating, f"{route.path} has no dependency from app.dependencies"
    guards = [call for call in originating if getattr(call, "__name__", "") != "get_db"]
    assert guards, f"{route.path} is protected but carries no auth guard"


def _protected_routes(application) -> list[ApiRoute]:
    return [
        route
        for route in iter_api_routes(application)
        if route.path.startswith("/api/v1") and route.path not in PUBLIC_PATHS
    ]


def test_every_protected_route_has_an_app_dependencies_guard(app):
    routes = _protected_routes(app)

    assert any(route.path.startswith("/api/v1/users") for route in routes), routes
    for route in routes:
        assert_role_guard(route)


def test_the_four_user_routes_are_protected(app):
    endpoints = {
        (method, route.path) for route in _protected_routes(app) for method in route.methods
    }

    assert {
        ("GET", "/api/v1/users"),
        ("POST", "/api/v1/users"),
        ("PATCH", f"{USERS_URL}/{{user_id}}"),
        ("POST", f"{USERS_URL}/{{user_id}}/reset-password"),
    } <= endpoints


def test_public_allowlist_holds_only_documented_paths():
    assert PUBLIC_PATHS <= DOCUMENTED_PUBLIC_PATHS


async def test_no_response_body_contains_a_password_hash(auth_client):
    admin = await auth_client("administrator")
    email = f"leak{next(_email_sequence)}@example.com"
    created = await admin.post(
        USERS_URL, json={"email": email, "full_name": "Leak Check", "role": "registrar"}
    )
    listing = await admin.get(USERS_URL, params={"q": email})
    me = await admin.get(ME_URL)

    for response in (created, listing, me):
        assert response.status_code in {200, 201}
        assert "password_hash" not in response.text
        assert "$argon2" not in response.text

    assert created.json()["temporary_password"] not in listing.text
    assert "password_hash" not in listing.json()["items"][0]
