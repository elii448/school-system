"""Flat, version-tolerant introspection of the application's route table.

Starlette 1.x records ``include_router`` as a lazy ``_IncludedRouter`` node
instead of copying its routes onto the parent, so code that walks ``app.routes``
only sees leaf routes registered directly on the app. Capability and role-guard
sweeps need every endpoint with its full path and its dependency callables, so
this module flattens the tree, resolving the recorded include prefix.

Any later feature that needs "every route under /api/v1" should use
``iter_api_routes(app)`` rather than ``app.routes``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI


@dataclass(frozen=True)
class ApiRoute:
    """One concrete endpoint: full path, methods and its dependency callables."""

    path: str
    methods: tuple[str, ...]
    dependency_calls: tuple[Callable[..., Any], ...]
    name: str


def _iter_flat(routes: Any, prefix: str = "") -> Iterator[ApiRoute]:
    for route in routes:
        include_context = getattr(route, "include_context", None)
        original_router = getattr(route, "original_router", None)
        if include_context is not None and original_router is not None:
            included_prefix = getattr(include_context, "prefix", "") or ""
            yield from _iter_flat(original_router.routes, prefix + included_prefix)
            continue

        methods = getattr(route, "methods", None)
        if not methods:
            continue

        calls: list[Callable[..., Any]] = []
        dependant = getattr(route, "dependant", None)
        if dependant is not None:
            for dependency in dependant.dependencies:
                call = getattr(dependency, "call", None)
                if call is not None:
                    calls.append(call)

        path = getattr(route, "path", "") or ""
        yield ApiRoute(
            path=f"{prefix}{path}",
            methods=tuple(sorted(methods)),
            dependency_calls=tuple(calls),
            name=getattr(route, "name", "") or "",
        )


def iter_api_routes(application: FastAPI) -> list[ApiRoute]:
    """Every endpoint registered on ``application``, with include prefixes applied."""
    return list(_iter_flat(application.routes))
