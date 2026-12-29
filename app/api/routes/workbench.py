# -*- coding: utf-8 -*-
"""M7-T4 workbench read endpoints (all scope-filtered by auth principal)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import AuthContext, require_auth
from app.domain.errors import AppError, ErrorCode
from app.execution.workbench import WorkbenchService
from app.infrastructure.db import business_connect

router = APIRouter(prefix="/api/v1/workbench", tags=["workbench"])


def _service(ctx: AuthContext = Depends(require_auth)) -> tuple[WorkbenchService, AuthContext]:
    return WorkbenchService(control_database=ctx.runtime.control_database), ctx


@router.get("/overview")
def workbench_overview(
    limit: int = Query(default=50, ge=1, le=500),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    data = service.snapshot(limit=limit, include_reconcile=True, user_id=ctx.principal.user_id)
    data["user_id"] = ctx.principal.user_id
    return data


@router.get("/sessions")
def workbench_sessions(
    limit: int = Query(default=50, ge=1, le=500),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    items = service.sessions(limit=limit, user_id=ctx.principal.user_id)
    return {"items": items, "count": len(items)}


@router.get("/approvals")
def workbench_approvals(
    limit: int = Query(default=100, ge=1, le=500),
    scope: str = Query(default="mine", pattern="^(mine|managed)$"),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    if scope == "managed":
        # Approver inbox: MANAGER/ADMIN may list tenant-scoped approvals to act on
        # other users' changes; everyone else stays on their own records.
        if not (ctx.principal.has_role("MANAGER") or ctx.principal.has_role("ADMIN")):
            raise AppError(ErrorCode.FORBIDDEN, "managed approvals require MANAGER or ADMIN role")
        conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT user_id FROM users WHERE tenant_id=%s AND status='ACTIVE'",
                    (ctx.principal.tenant_id,),
                )
                user_ids = [row["user_id"] for row in cur.fetchall()]
        finally:
            conn.close()
        items = service.approvals(limit=limit, user_ids=user_ids)
        return {"items": items, "count": len(items), "scope": "managed"}
    items = service.approvals(limit=limit, user_id=ctx.principal.user_id)
    return {"items": items, "count": len(items), "scope": "mine"}


@router.get("/receipts")
def workbench_receipts(
    limit: int = Query(default=100, ge=1, le=500),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    items = service.receipts(limit=limit, user_id=ctx.principal.user_id)
    return {"items": items, "count": len(items)}


@router.get("/verifications")
def workbench_verifications(
    limit: int = Query(default=100, ge=1, le=500),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    items = service.verifications(limit=limit, user_id=ctx.principal.user_id)
    return {"items": items, "count": len(items)}


@router.get("/reconcile")
def workbench_reconcile(
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, _ctx = bundle
    return service.reconcile()