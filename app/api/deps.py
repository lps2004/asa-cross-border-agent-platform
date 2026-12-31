# -*- coding: utf-8 -*-
"""Request context, dev-header authentication and scope guards for M7 API."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fastapi import Request

from app.domain.errors import AppError, ErrorCode
from app.identity.auth import AuthService, auth_mode
from app.identity.models import Principal
from app.identity.service import IdentityService
from app.infrastructure.db import business_connect


@dataclass(frozen=True)
class Runtime:
    database: str | None
    control_database: str | None


@dataclass(frozen=True)
class AuthContext:
    principal: Principal
    env_id: str
    runtime: Runtime


def resolve_control_database(intel_database: str | None) -> str | None:
    if intel_database is None:
        return None
    try:
        from scripts import _env
        topology = _env.schema_topology()
        intel = topology["intel"]
        if intel_database == intel.get("test_name"):
            return topology["control"].get("test_name")
        if intel_database == intel.get("name"):
            return topology["control"].get("name")
    except Exception:  # noqa: BLE001
        pass
    return None


def resolve_supply_database(intel_database: str | None) -> str | None:
    if intel_database is None:
        return None
    try:
        from scripts import _env
        topology = _env.schema_topology()
        intel = topology["intel"]
        if intel_database == intel.get("test_name"):
            return topology["supply"].get("test_name")
        if intel_database == intel.get("name"):
            return topology["supply"].get("name")
    except Exception:  # noqa: BLE001
        pass
    return None


def resolve_trade_database(intel_database: str | None) -> str | None:
    if intel_database is None:
        return None
    try:
        from scripts import _env
        topology = _env.schema_topology()
        intel = topology["intel"]
        if intel_database == intel.get("test_name"):
            return topology["trade"].get("test_name")
        if intel_database == intel.get("name"):
            return topology["trade"].get("name")
    except Exception:  # noqa: BLE001
        pass
    return None


def runtime_from(request: Request) -> Runtime:
    state = request.app.state
    return Runtime(database=getattr(state, "database", None), control_database=getattr(state, "control_database", None))


def _identity_field_guard(data: Any, principal: Principal, *, where: str) -> None:
    if isinstance(data, dict):
        for key in ("tenant_id", "user_id", "env_id"):
            if key in data:
                value = data[key]
                expected = {
                    "tenant_id": principal.tenant_id,
                    "user_id": principal.user_id,
                    "env_id": None,
                }[key]
                if key == "env_id" or value != expected:
                    code = ErrorCode.INVALID_ARGUMENT if value == expected else ErrorCode.FORBIDDEN
                    raise AppError(code, f"{where} identity field '{key}' is not allowed; use headers")
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"{where} identity field '{key}' is not allowed; use headers")
        for value in data.values():
            _identity_field_guard(value, principal, where=where)
    elif isinstance(data, list):
        for item in data:
            _identity_field_guard(item, principal, where=where)


def _warehouse_guard(principal: Principal, warehouse_id: Any) -> None:
    if warehouse_id is None:
        return
    if not isinstance(warehouse_id, str) or not warehouse_id:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid warehouse_id")
    if not any(g.matches(warehouse_id=warehouse_id) for g in principal.grants):
        raise AppError(ErrorCode.FORBIDDEN, "warehouse is outside authorized scope")


async def require_auth(request: Request) -> AuthContext:
    rt = runtime_from(request)
    if auth_mode() == "jwt":
        authorization = (request.headers.get("Authorization") or "").strip()
        if not authorization.lower().startswith("bearer "):
            raise AppError(ErrorCode.UNAUTHORIZED, "missing bearer access token")
        token = authorization.split(" ", 1)[1].strip()
        try:
            principal, env_id = AuthService(database=rt.database).authenticate_access_token(token)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token") from exc
        tenant_id = principal.tenant_id
        user_id = principal.user_id
    else:
        tenant_id = (request.headers.get("X-Tenant-Id") or "").strip()
        env_id = (request.headers.get("X-Environment-Id") or "").strip()
        user_id = (request.headers.get("X-User-Id") or "").strip()
        if not tenant_id or not env_id or not user_id:
            raise AppError(ErrorCode.UNAUTHORIZED, "missing development identity headers")
        identity = IdentityService(database=rt.database)
        principal = identity.load_principal(tenant_id, user_id)
        if principal is None:
            raise AppError(ErrorCode.UNAUTHORIZED, "unknown or inactive principal")

        conn = business_connect("intel", rt.database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT tenant_id FROM environments WHERE env_id=%s", (env_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            raise AppError(ErrorCode.FORBIDDEN, "environment not found")
        if row["tenant_id"] != tenant_id:
            raise AppError(ErrorCode.FORBIDDEN, "environment does not belong to tenant")

    # Identity must only come from headers/bearer; reject forged query/body fields.
    for key in request.query_params.keys():
        if key in {"tenant_id", "user_id", "env_id"}:
            value = request.query_params.get(key)
            expected = {"tenant_id": tenant_id, "user_id": user_id, "env_id": env_id}[key]
            code = ErrorCode.FORBIDDEN if value != expected else ErrorCode.INVALID_ARGUMENT
            raise AppError(code, f"query identity field '{key}' is not allowed; use headers")
    if "warehouse_id" in request.query_params:
        _warehouse_guard(principal, request.query_params.get("warehouse_id"))

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            raw = await request.body()
            if raw:
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid JSON body") from exc
                _identity_field_guard(body, principal, where="body")
                if isinstance(body, dict) and "warehouse_id" in body:
                    _warehouse_guard(principal, body.get("warehouse_id"))
    return AuthContext(principal=principal, env_id=env_id, runtime=rt)