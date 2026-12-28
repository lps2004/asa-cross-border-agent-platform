# -*- coding: utf-8 -*-
"""M4 X01 write-tool handlers (controlled execution path).

Kept separate from `build_default_handlers` so the M3 read-only default gateway
still reports write tools as TOOL_NOT_AVAILABLE unless execution services are
explicitly wired in.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from app.decisions.service import ChangeService, DEFAULT_AS_OF
from app.domain.errors import AppError, ErrorCode
from app.execution.service import ExecutionService
from app.tools.gateway import Handler
from app.tools.models import ToolContext, ToolOutput


def _ctx_as_of(ctx: ToolContext) -> str:
    return ctx.as_of or os.environ.get("ASA_AS_OF", DEFAULT_AS_OF)


def _ctx_now(ctx: ToolContext) -> datetime | None:
    """Tool runtime is deterministic: use the caller's as_of as logical now."""
    raw = (ctx.as_of or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _session_id(ctx: ToolContext) -> str:
    sid = getattr(ctx, "session_id", "") or str((ctx.metadata or {}).get("session_id") or "")
    if not sid:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "session_id is required in ToolContext")
    if not ctx.run_id:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "run_id is required in ToolContext")
    return sid


def _require_warehouse(ctx: ToolContext, warehouse_id: str) -> None:
    if warehouse_id not in set(ctx.scope_warehouses or ()):
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"warehouse {warehouse_id} not found in caller scope")


def _require_customer(ctx: ToolContext, user_id: str) -> None:
    if ctx.scope_customers and user_id not in set(ctx.scope_customers):
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "order not found in caller scope")


def build_execution_handlers(
    *,
    changes: ChangeService | None = None,
    execution: ExecutionService | None = None,
) -> dict[str, Handler]:
    svc_changes = changes or ChangeService()
    svc_exec = execution or ExecutionService()
    if changes is None and execution is not None:
        svc_changes = ChangeService(
            control_database=execution.control_database,
            supply=execution.supply, trade=execution.trade,
        )

    def stage_replenishment(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        sid = _session_id(ctx)
        _require_warehouse(ctx, args["warehouse_id"])
        if not ctx.user_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "user_id is required in ToolContext")
        data = svc_changes.stage_replenishment(
            sid, ctx.run_id, ctx.user_id, args["warehouse_id"], args["sku_ids"],
            plan_calc_id=args.get("plan_calc_id"), as_of=_ctx_as_of(ctx),
        )
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    def stage_refund_change(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        sid = _session_id(ctx)
        if not ctx.user_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "user_id is required in ToolContext")
        _require_customer(ctx, ctx.user_id)
        data = svc_changes.stage_refund(
            sid, ctx.run_id, ctx.user_id, args["order_no"], args["reason_code"], args["items"],
            calc_id=args.get("calc_id"), as_of=_ctx_as_of(ctx),
        )
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    def stage_address_change(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        sid = _session_id(ctx)
        if not ctx.user_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "user_id is required in ToolContext")
        _require_customer(ctx, ctx.user_id)
        data = svc_changes.stage_address_change(
            sid, ctx.run_id, ctx.user_id, args["order_no"], args["new_address"],
            as_of=_ctx_as_of(ctx),
        )
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    def stage_internal_ticket(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        sid = _session_id(ctx)
        if not ctx.user_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "user_id is required in ToolContext")
        _require_customer(ctx, ctx.user_id)
        data = svc_changes.stage_internal_ticket(
            sid, ctx.run_id, ctx.user_id, args["order_no"], args["subject"], args["detail"],
        )
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    def apply_change(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _session_id(ctx)
        data = svc_exec.apply_change(
            args["change_id"], actor_role=ctx.role_code,
            idempotency_key=args.get("idempotency_key"), now=_ctx_now(ctx),
        )
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    def verify_change(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _session_id(ctx)
        data = svc_exec.verify_change(
            args["change_id"], actor_role=ctx.role_code, now=_ctx_now(ctx),
        )
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    def get_change_status(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        data = svc_exec.get_change_status(args["change_id"])
        return ToolOutput(result=data, citations=(f"change:{data['change_id']}",))

    return {
        "stage_replenishment": stage_replenishment,
        "stage_refund_change": stage_refund_change,
        "stage_address_change": stage_address_change,
        "stage_internal_ticket": stage_internal_ticket,
        "apply_change": apply_change,
        "verify_change": verify_change,
        "get_change_status": get_change_status,
    }