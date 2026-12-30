# -*- coding: utf-8 -*-
"""M18 authentication routes: config, login, refresh, logout and current principal."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import AuthContext, require_auth
from app.api.errors import envelope, trace_id_for
from app.domain.errors import AppError
from app.identity.auth import (
    REFRESH_COOKIE, REFRESH_COOKIE_PATH, AuthService, auth_config, is_production, me_payload,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)
    env_id: str | None = Field(default=None, max_length=24)


def _auth_service(request: Request) -> AuthService:
    database = getattr(request.app.state, "database", None)
    return AuthService(database=database)


def _set_refresh_cookie(response: Response, token: str, expires_at: datetime | None) -> None:
    max_age = None
    if expires_at is not None:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        max_age = max(0, int((expires_at - now).total_seconds()))
    response.set_cookie(
        key=REFRESH_COOKIE, value=token, max_age=max_age, path=REFRESH_COOKIE_PATH,
        httponly=True, samesite="strict", secure=is_production(),
    )


@router.get("/config")
def get_auth_config() -> dict[str, Any]:
    return auth_config()


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    client_ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if not client_ip:
        client_ip = request.client.host if request.client else "unknown"
    result = _auth_service(request).login(
        body.username, body.password, env_id=body.env_id, client_ip=client_ip,
    )
    refresh_token = result.pop("_refresh_token", None)
    expires_at = result.get("refresh_expires_at")
    if refresh_token:
        parsed = datetime.fromisoformat(expires_at) if expires_at else None
        _set_refresh_cookie(response, refresh_token, parsed)
    return result


@router.post("/refresh")
def refresh(request: Request, response: Response):  # noqa: ANN201
    token = request.cookies.get(REFRESH_COOKIE)
    try:
        result = _auth_service(request).refresh(token)
    except AppError as exc:
        code = exc.code.value if hasattr(exc.code, "value") else str(exc.code)
        failure = envelope(code, exc.message or code, status_code=401, trace_id=trace_id_for(request))
        failure.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
        return failure
    refresh_token = result.pop("_refresh_token", None)
    expires_at = result.get("refresh_expires_at")
    if refresh_token:
        parsed = datetime.fromisoformat(expires_at) if expires_at else None
        _set_refresh_cookie(response, refresh_token, parsed)
    return result


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, Any]:
    _auth_service(request).logout(request.cookies.get(REFRESH_COOKIE))
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
    return {"ok": True}


@router.get("/me")
def me(ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    return me_payload(ctx.principal, ctx.env_id)
