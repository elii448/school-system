"""Role capability matrix.

``require_role`` (PROTOCOL) is the coarse gate; ``CAPABILITIES`` is the fine one
used by read-heavy endpoints. The matrix is intentionally small and explicit —
every code in it is asserted by a later feature's RBAC test.
"""

from __future__ import annotations

ROLES: tuple[str, ...] = ("administrator", "registrar", "accounting")

ADMINISTRATOR = "administrator"
REGISTRAR = "registrar"
ACCOUNTING = "accounting"

CAPABILITIES: dict[str, set[str]] = {
    ADMINISTRATOR: {
        "users:read",
        "users:write",
        "config:read",
        "config:write",
        "students:read",
        "enrollment:read",
        "grades:read",
        "ledger:read",
        "reports:read",
        "system:read",
        "system:write",
    },
    REGISTRAR: {
        "students:read",
        "students:write",
        "config:read",
        "enrollment:read",
        "enrollment:write",
        "grades:read",
        "grades:write",
        "ledger:read",
        "reports:read",
    },
    ACCOUNTING: {
        "ledger:read",
        "ledger:write",
        "students:read",
        "enrollment:read",
        "config:read",
        "reports:read",
    },
}


def has_capability(role: str, capability: str) -> bool:
    return capability in CAPABILITIES.get(role, set())


def capabilities_for(role: str) -> set[str]:
    return set(CAPABILITIES.get(role, set()))
