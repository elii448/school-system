"""Async engine, declarative base and SQLite durability pragmas.

Every connection gets ``journal_mode=WAL``, ``foreign_keys=ON`` and
``busy_timeout=5000``: SQLite is single-writer and the connection-level pragmas
are what make the ledger and the partial unique indexes reliable.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator

from sqlalchemy import DateTime, event, func, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import settings, utcnow


class Base(DeclarativeBase):
    """Declarative base shared by every model module."""


class TimestampMixin:
    """``created_at``/``updated_at`` in UTC.

    Python-side defaults keep the values timezone-aware on every backend; the
    server default is the database-level safety net. ``onupdate`` is what makes
    ``expected_updated_at`` optimistic concurrency detectable at all.
    """

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
        nullable=False,
    )


def sqlite_path_from_url(database_url: str) -> str:
    """Return the on-disk path of a SQLite URL, e.g. for backups and status.

    ``sqlite+aiosqlite:///./data/school.db`` -> ``./data/school.db``.
    """
    url: URL = make_url(database_url)
    if not url.drivername.startswith("sqlite"):
        raise ValueError(f"not a sqlite url: {database_url}")
    if not url.database or url.database == ":memory:":
        return ":memory:"
    return url.database


def _install_sqlite_pragmas(engine: AsyncEngine) -> None:
    """Attach the durability pragmas to the *sync* engine behind an async one.

    ``AsyncEngine`` itself never emits ``connect``; the listener must live on
    ``engine.sync_engine`` or it silently never fires.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()


def create_db_engine(database_url: str | None = None) -> AsyncEngine:
    """Build an engine with the shared pragma listener installed."""
    url = database_url or settings.database_url
    engine = create_async_engine(url, future=True, pool_pre_ping=True)
    if url.startswith("sqlite"):
        _install_sqlite_pragmas(engine)
    return engine


engine: AsyncEngine = create_db_engine()
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine, expire_on_commit=False, autoflush=False
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Yield a session without an open transaction.

    Features that need a write lock issue ``BEGIN IMMEDIATE`` themselves (see
    ``begin_immediate``); opening a transaction here would make that a no-op.
    """
    async with async_session_factory() as session:
        yield session


async def begin_immediate(session: AsyncSession) -> None:
    """Take the SQLite write lock up front (single-writer, serialised writes)."""
    await session.execute(text("BEGIN IMMEDIATE"))
