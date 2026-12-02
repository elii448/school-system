"""The ``{items, total, page, page_size}`` collection envelope.

``Page[T]`` must be a real generic model: a plain ``dict`` breaks the generated
OpenAPI schema and therefore every frontend type.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Query
from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


class Page[T](BaseModel):
    """One page of a collection, always with the same four keys."""

    items: list[T]
    total: int
    page: int
    page_size: int


class PageParams(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)


def page_params(
    page: Annotated[int, Query(ge=1, description="1-based page number")] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> PageParams:
    """Shared ``?page=&page_size=`` dependency for every list endpoint."""
    return PageParams(page=page, page_size=page_size)


PageParamsDep = Annotated[PageParams, Query()]


def _has_ordering(stmt: Select[Any]) -> bool:
    # SQLAlchemy exposes no public "is ordered" predicate; the private tuple is
    # stable across 1.4/2.x and is the only way to honour a caller's ORDER BY.
    return bool(getattr(stmt, "_order_by_clauses", ()))


def _default_id_column(stmt: Select[Any]) -> Any | None:
    for description in stmt.column_descriptions:
        entity = description.get("entity")
        if entity is not None and hasattr(entity, "id"):
            return entity.id
    return None


async def paginate(
    db: AsyncSession,
    stmt: Select[Any],
    page: int,
    page_size: int,
    *,
    id_column: Any | None = None,
) -> Page[Any]:
    """Execute ``stmt`` as one page.

    Applies deterministic ``ORDER BY id`` only when the caller supplied no
    ordering, so feature-specific sorts (``start_date DESC``, ``last_name``)
    survive.
    """
    if page < 1:
        raise ValueError("page must be >= 1")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")

    ordered = stmt
    if not _has_ordering(stmt):
        column = id_column if id_column is not None else _default_id_column(stmt)
        if column is not None:
            ordered = stmt.order_by(column)

    count_stmt = select(func.count()).select_from(ordered.order_by(None).subquery())
    total = int((await db.execute(count_stmt)).scalar_one())

    page_stmt = ordered.offset((page - 1) * page_size).limit(page_size)
    rows = (await db.execute(page_stmt)).scalars().all()
    return Page[Any](items=list(rows), total=total, page=page, page_size=page_size)
