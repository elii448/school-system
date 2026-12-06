"""``/api/v1/users`` — administrator-only user and role administration.

The router stays thin: it parses and validates the request, calls
``user_service``, translates the service's domain errors into problem+json
responses and shapes the answer. Every route is gated by
``require_role("administrator")`` and commits nothing itself.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.dependencies import DbSession, require_role
from app.errors import AppError, Conflict, NotFound
from app.models.user import User
from app.pagination import Page, PageParams, page_params
from app.schemas.common import Role
from app.schemas.user import (
    TemporaryPasswordResponse,
    UserCreatedResponse,
    UserCreateRequest,
    UserSummary,
    UserUpdateRequest,
)
from app.services import user_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}

# The acting administrator: the guard is a dependency from ``app.dependencies``,
# which is what the RBAC sweep in tests/test_rbac_matrix.py proves.
AdminUser = Annotated[User, Depends(require_role("administrator"))]


def _translate(error: user_service.UserDomainError) -> AppError:
    """Map a service rule violation onto the HTTP contract."""
    if isinstance(error, user_service.UserNotFound):
        return NotFound(str(error), code="user_not_found")
    if isinstance(error, user_service.EmailAlreadyExists):
        return Conflict(str(error), code="email_already_exists")
    if isinstance(error, user_service.SelfLockout):
        return Conflict(str(error), code="self_lockout")
    if isinstance(error, user_service.LastAdministrator):
        return Conflict(str(error), code="last_administrator")
    return Conflict(str(error))


@router.get(
    "",
    response_model=Page[UserSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_users(
    db: DbSession,
    actor: AdminUser,
    params: Annotated[PageParams, Depends(page_params)],
    q: str | None = None,
    role: Role | None = None,
    is_active: bool | None = None,
) -> Page[UserSummary]:
    """List accounts, filterable by text, role and active state."""
    page = await user_service.list_users(db, q=q, role=role, is_active=is_active, page=params)
    return Page[UserSummary](
        items=[UserSummary.model_validate(user) for user in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=UserCreatedResponse,
    responses={401: _PROBLEM, 403: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def create_user(
    payload: UserCreateRequest,
    db: DbSession,
    actor: AdminUser,
) -> UserCreatedResponse:
    """Create an account; the temporary password is returned exactly once."""
    try:
        user, password = await user_service.create_user(
            db,
            actor=actor,
            email=str(payload.email),
            full_name=payload.full_name,
            role=payload.role,
        )
    except user_service.UserDomainError as error:
        raise _translate(error) from error
    return UserCreatedResponse(user=UserSummary.model_validate(user), temporary_password=password)


@router.patch(
    "/{user_id}",
    response_model=UserSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM, 422: _PROBLEM},
)
async def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    db: DbSession,
    actor: AdminUser,
) -> UserSummary:
    """Change a name, a role or the active flag of one account."""
    try:
        user = await user_service.update_user(
            db,
            actor=actor,
            user_id=user_id,
            full_name=payload.full_name,
            role=payload.role,
            is_active=payload.is_active,
        )
    except user_service.UserDomainError as error:
        raise _translate(error) from error
    return UserSummary.model_validate(user)


@router.post(
    "/{user_id}/reset-password",
    response_model=TemporaryPasswordResponse,
    responses={401: _PROBLEM, 403: _PROBLEM, 404: _PROBLEM},
)
async def reset_password(
    user_id: int,
    db: DbSession,
    actor: AdminUser,
) -> TemporaryPasswordResponse:
    """Issue a one-time password, force rotation and revoke live sessions."""
    try:
        password = await user_service.reset_password(db, actor=actor, user_id=user_id)
    except user_service.UserDomainError as error:
        raise _translate(error) from error
    return TemporaryPasswordResponse(temporary_password=password)
