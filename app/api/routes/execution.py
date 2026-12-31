# -*- coding: utf-8 -*-
"""M7-T6 human approval + execution trigger APIs (server-side X01 identity)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from app.api.deps import AuthContext, require_auth, resolve_supply_database
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.preview import ExecutionPreviewService
from app.execution.service import ExecutionService
from app.infrastructure.db import business_connect

router = APIRouter(prefix="/api/v1", tags=["execution"])


class GateDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    consumer_generation: int
    decision_json: dict[str, Any] | None = None


class ApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consumer_generation: int | None = None


def _control_conn(ctx: AuthContext):
    return business_connect("control", ctx.runtime.control_database, autocommit=True, dict_cursor=True)


def _owner_tenant(ctx: AuthContext, user_id: str) -> str | None:
    conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tenant_id FROM users WHERE user_id=%s", (user_id,))
            row = cur.fetchone()
            return row["tenant_id"] if row else None
    finally:
        conn.close()


def _change_row(ctx: AuthContext, change_id: str) -> dict[str, Any]:
    conn = _control_conn(ctx)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT c.change_id, c.session_id, c.run_id, c.user_id, c.action, c.status, "
                " s.user_id AS session_user_id "
                "FROM changes c LEFT JOIN sessions s ON s.session_id=c.session_id WHERE c.change_id=%s",
                (change_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
    owner = row["user_id"]
    if row.get("session_user_id") not in (None, owner):
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
    if _owner_tenant(ctx, owner) != ctx.principal.tenant_id:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
    return row


def _authorize_change(ctx: AuthContext, change_id: str, allowed_roles: tuple[str, ...]) -> dict[str, Any]:
    row = _change_row(ctx, change_id)
    if row["user_id"] == ctx.principal.user_id:
        return row
    if not any(ctx.principal.has_role(role) for role in allowed_roles):
        raise AppError(ErrorCode.FORBIDDEN, "change is outside authorized scope")
    return row


def _gate_change_id(ctx: AuthContext, gate_id: str) -> str:
    conn = _control_conn(ctx)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT change_id FROM gates WHERE gate_id=%s", (gate_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "gate not found")
    return row["change_id"]


def _execution_service(ctx: AuthContext) -> ExecutionService:
    return ExecutionService(control_database=ctx.runtime.control_database)


def _change_service(ctx: AuthContext) -> ChangeService:
    return ChangeService(control_database=ctx.runtime.control_database)


@router.post("/gates/{gate_id}/decision")
def decide_gate(
    gate_id: str,
    body: GateDecisionRequest,
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    change_id = _gate_change_id(ctx, gate_id)
    _authorize_change(ctx, change_id, ("MANAGER",))
    actor_role = "MANAGER" if ctx.principal.has_role("MANAGER") else None
    return _change_service(ctx).decide_gate(
        gate_id, decision=body.decision, decided_by=ctx.principal.user_id,
        consumer_generation=body.consumer_generation, actor_role=actor_role,
        decided_via="api", decision_json=body.decision_json,
    )


@router.post("/changes/{change_id}/apply")
def apply_change(
    change_id: str,
    body: ApplyRequest | None = None,
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    _authorize_change(ctx, change_id, ("EXECUTOR", "ADMIN"))
    generation = body.consumer_generation if body is not None else None
    if generation is None:
        conn = _control_conn(ctx)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT r.consumer_generation FROM runs r JOIN changes c ON c.run_id=r.run_id "
                    "WHERE c.change_id=%s", (change_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is not None:
            generation = int(row["consumer_generation"])
    return _execution_service(ctx).apply_change(
        change_id, actor_role="X01", consumer_generation=generation, idempotency_key=change_id,
    )


@router.post("/changes/{change_id}/poll-receipt")
def poll_receipt(
    change_id: str,
    allow_resend: bool = Query(default=False),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    _authorize_change(ctx, change_id, ("EXECUTOR", "MANAGER", "AUDITOR", "ADMIN"))
    return _execution_service(ctx).poll_receipt(change_id, actor_role="X01", allow_resend=allow_resend)


@router.post("/changes/{change_id}/verify")
def verify_change(change_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    _authorize_change(ctx, change_id, ("EXECUTOR", "MANAGER", "AUDITOR", "ADMIN"))
    return _execution_service(ctx).verify_change(change_id)


@router.get("/changes/{change_id}")
def get_change(change_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    _authorize_change(ctx, change_id, ("MANAGER", "EXECUTOR", "AUDITOR", "ADMIN"))
    return _execution_service(ctx).get_change_status(change_id)


@router.get("/changes/{change_id}/preview")
def preview_change(change_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """M21 read-only pre-execution preview; never writes to any table."""
    _authorize_change(ctx, change_id, ("MANAGER", "EXECUTOR", "AUDITOR", "ADMIN"))
    service = ExecutionPreviewService(
        control_database=ctx.runtime.control_database,
        supply_database=resolve_supply_database(ctx.runtime.database),
    )
    return service.preview(ctx, change_id)