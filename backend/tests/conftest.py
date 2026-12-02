"""Shared test fixtures for every backend feature.

`conftest.py` is a shared file: no later feature may edit it, so the fixture
surface here is deliberately the whole union the 16 later backend test suites
need — a per-test SQLite file, an async engine with the durability pragmas, a
raw session for index proofs, a cookie-carrying client, role-bound clients, a
user factory with a known password, audit access and a clock.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import app.models  # noqa: F401 - importing completes Base.metadata
import pytest
from app.config import settings, utcnow
from app.database import Base, create_db_engine
from app.dependencies import get_db
from app.main import create_app
from app.models.audit_log import AuditLog
from app.models.session import Session as SessionRow
from app.models.user import User
from app.security import hash_password, hash_token, new_session_token
from freezegun import freeze_time as _freeze_time
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

DEFAULT_PASSWORD = "secret123"
DEFAULT_TTL_HOURS = 12


# --------------------------------------------------------------- database ---
@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """A per-test SQLite file (never the shared ./data/school.db)."""
    return tmp_path / "school.db"


@pytest.fixture
async def engine(db_path: Path) -> AsyncIterator[AsyncEngine]:
    """Async engine on the test file, schema created from ``Base.metadata``.

    ``create_all`` (not Alembic) is what the later partial-unique-index proofs
    require: they insert raw rows and expect ``IntegrityError``.
    """
    eng = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    async with eng.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
async def session(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """A raw session for direct SQL and constraint proofs."""
    async with session_factory() as raw_session:
        yield raw_session


# -------------------------------------------------------------------- app ---
@pytest.fixture
def app(engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession]):
    """The real app with ``get_db`` bound to the test database."""
    application = create_app()

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as db_session:
            yield db_session

    application.dependency_overrides[get_db] = _override_get_db
    return application


@pytest.fixture
async def client(app) -> AsyncIterator[AsyncClient]:
    """Cookie-stateful client; sends no X-Requested-With or Origin by default."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:
        yield http


@pytest.fixture
def client_factory(app) -> Callable[..., AsyncClient]:
    """Build clients with a chosen source IP (rate-limit and lockout tests)."""

    def _make(*, ip: str | None = None) -> AsyncClient:
        if ip is None:
            transport = ASGITransport(app=app)
        else:
            transport = ASGITransport(app=app, client=(ip, 4321))
        return AsyncClient(transport=transport, base_url="http://testserver")

    return _make


@pytest.fixture
async def anon_client(client_factory) -> AsyncIterator[AsyncClient]:
    """A fresh client with no cookies and no session history."""
    async with client_factory() as http:
        yield http


# --------------------------------------------------------------- settings ---
@pytest.fixture
def settings_override(monkeypatch: pytest.MonkeyPatch) -> Callable[..., object]:
    """Mutate the shared Settings object for one test (secure cookie, backup dir)."""

    def _apply(**values: object) -> object:
        for key, value in values.items():
            monkeypatch.setattr(settings, key, value)
        return settings

    return _apply


@pytest.fixture(autouse=True)
def _test_cookie_is_insecure(monkeypatch: pytest.MonkeyPatch) -> None:
    # A Secure cookie is not returned by the httpx transport over http://.
    monkeypatch.setattr(settings, "session_secure", False)


# ------------------------------------------------------------------ users ---
class UserFactory:
    """Create users with a known password and any flag combination."""

    password: str = DEFAULT_PASSWORD

    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory
        self._seq = 0

    async def __call__(
        self,
        role: str = "registrar",
        *,
        email: str | None = None,
        password: str | None = None,
        full_name: str | None = None,
        is_active: bool = True,
        must_change_password: bool = False,
        failed_attempts: int = 0,
        locked_until: dt.datetime | None = None,
    ) -> User:
        self._seq += 1
        plaintext = password or self.password
        user = User(
            email=email or f"{role}{self._seq}@example.com",
            full_name=full_name or f"{role.title()} {self._seq}",
            role=role,
            password_hash=hash_password(plaintext),
            is_active=is_active,
            must_change_password=must_change_password,
            failed_attempts=failed_attempts,
            locked_until=locked_until,
        )
        async with self._factory() as db_session:
            db_session.add(user)
            await db_session.commit()
            await db_session.refresh(user)
        return user


@pytest.fixture
def user_factory(session_factory: async_sessionmaker[AsyncSession]) -> UserFactory:
    return UserFactory(session_factory)


# ---------------------------------------------------------------- session ---
class AuthClientFactory:
    """Clients holding a real session row, optionally for a specific user."""

    def __init__(self, app, factory: async_sessionmaker[AsyncSession]) -> None:
        self._app = app
        self._factory = factory
        self._seq = 0
        self._clients: list[AsyncClient] = []

    async def create_user(self, role: str) -> User:
        self._seq += 1
        user = User(
            email=f"{role}{self._seq}-auth@example.com",
            full_name=f"{role.title()} Auth {self._seq}",
            role=role,
            password_hash=hash_password(DEFAULT_PASSWORD),
            is_active=True,
            must_change_password=False,
        )
        async with self._factory() as db_session:
            db_session.add(user)
            await db_session.commit()
            await db_session.refresh(user)
        return user

    async def __call__(
        self,
        actor: str | User | None = None,
        *,
        role: str = "registrar",
        user: User | None = None,
        expires_at: dt.datetime | None = None,
        revoked: bool = False,
    ) -> AsyncClient:
        if isinstance(actor, User):
            target = actor
        elif user is not None:
            target = user
        else:
            target = await self.create_user(actor or role)

        token = new_session_token()
        row = SessionRow(
            token_hash=hash_token(token),
            user_id=target.id,
            expires_at=expires_at or utcnow() + dt.timedelta(hours=DEFAULT_TTL_HOURS),
            revoked_at=utcnow() if revoked else None,
            ip="127.0.0.1",
            user_agent="pytest",
        )
        async with self._factory() as db_session:
            db_session.add(row)
            await db_session.commit()

        http = AsyncClient(transport=ASGITransport(app=self._app), base_url="http://testserver")
        http.cookies.set(settings.session_cookie_name, token)
        self._clients.append(http)
        return http

    async def aclose(self) -> None:
        for http in self._clients:
            await http.aclose()
        self._clients.clear()


@pytest.fixture
async def auth_client(
    app, session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AuthClientFactory]:
    factory = AuthClientFactory(app, session_factory)
    yield factory
    await factory.aclose()


# ------------------------------------------------------------------ audit ---
@pytest.fixture
def audit_rows(session_factory: async_sessionmaker[AsyncSession]) -> Callable[..., object]:
    """Audit rows in insertion order, from a passed session or a fresh one."""

    async def _rows(db_session: AsyncSession | None = None) -> list[AuditLog]:
        if db_session is not None:
            result = await db_session.execute(select(AuditLog).order_by(AuditLog.id))
            return list(result.scalars().all())
        async with session_factory() as own_session:
            result = await own_session.execute(select(AuditLog).order_by(AuditLog.id))
            return list(result.scalars().all())

    return _rows


# ------------------------------------------------------------------ clock ---
@pytest.fixture
def freeze_time() -> Callable[..., object]:
    """``freezegun``'s freeze_time, so time-dependent tests share one import."""
    return _freeze_time
