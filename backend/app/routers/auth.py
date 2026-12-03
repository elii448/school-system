"""``/api/v1/auth`` — login, logout, the current user and password rotation.

The router stays thin: it parses the request, calls ``auth_service`` and shapes
the response. The cookie is always attached to the injected ``Response`` (never
to a returned ``Response`` object, whose headers would bypass ``response_model``).
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.config import settings
from app.dependencies import CurrentUser, DbSession
from app.schemas.auth import (
    AuthUser,
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    MeResponse,
)
from app.security import clear_session_cookie, set_session_cookie
from app.services import auth_service

router = APIRouter()

_PROBLEM = {"content": {"application/problem+json": {}}}


@router.post(
    "/login",
    response_model=LoginResponse,
    responses={401: _PROBLEM, 403: _PROBLEM, 423: _PROBLEM, 429: _PROBLEM},
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> LoginResponse:
    user, token = await auth_service.login(
        db, email=payload.email, password=payload.password, request=request
    )
    set_session_cookie(response, token, settings.session_ttl_hours)
    return LoginResponse(user=AuthUser.model_validate(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def logout(
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DbSession,
) -> None:
    await auth_service.logout(db, request=request, user=user)
    clear_session_cookie(response)


@router.get("/me", response_model=MeResponse)
async def me(user: CurrentUser) -> MeResponse:
    return MeResponse.model_validate(user)


@router.post(
    "/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses={400: _PROBLEM, 401: _PROBLEM, 422: _PROBLEM, 429: _PROBLEM},
)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: DbSession,
) -> None:
    await auth_service.change_password(
        db,
        request=request,
        current_password=payload.current_password,
        new_password=payload.new_password,
        rotation_ticket=payload.rotation_ticket,
    )
