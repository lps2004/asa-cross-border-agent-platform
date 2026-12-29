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
    offset: int = Query(default=0, ge=0),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    data = service.snapshot(limit=limit, offset=offset, include_reconcile=True, user_id=ctx.principal.user_id)
    data["user_id"] = ctx.principal.user_id
    return data


@router.get("/sessions")
def workbench_sessions(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    return service.sessions_page(limit=limit, user_id=ctx.principal.user_id, offset=offset)


def _tenant_user_ids(ctx: AuthContext) -> list[str]:
    conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id FROM users WHERE tenant_id=%s AND status='ACTIVE'",
                (ctx.principal.tenant_id,),
            )
            return [row["user_id"] for row in cur.fetchall()]
    finally:
        conn.close()


@router.get("/approvals")
def workbench_approvals(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    scope: str = Query(default="mine", pattern="^(mine|managed|executable)$"),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    if scope == "managed":
        # Approver inbox: MANAGER/ADMIN may list tenant-scoped approvals to act on
        # other users' changes; everyone else stays on their own records.
        if not (ctx.principal.has_role("MANAGER") or ctx.principal.has_role("ADMIN")):
            raise AppError(ErrorCode.FORBIDDEN, "managed approvals require MANAGER or ADMIN role")
        page = service.approvals_page(limit=limit, offset=offset, user_ids=_tenant_user_ids(ctx))
        page["scope"] = "managed"
        return page
    if scope == "executable":
        # Executor inbox: only EXECUTOR/ADMIN may list approved changes waiting to
        # be applied for their tenant; MANAGER stays on the approver inbox.
        if not (ctx.principal.has_role("EXECUTOR") or ctx.principal.has_role("ADMIN")):
            raise AppError(ErrorCode.FORBIDDEN, "executable approvals require EXECUTOR or ADMIN role")
        page = service.approvals_page(
            limit=limit, offset=offset, user_ids=_tenant_user_ids(ctx), executable_only=True,
        )
        page["scope"] = "executable"
        return page
    page = service.approvals_page(limit=limit, offset=offset, user_id=ctx.principal.user_id)
    page["scope"] = "mine"
    return page


def _read_scope(ctx: AuthContext, scope: str) -> list[str] | None:
    """Resolve tenant-scoped execution read views; default mine stays unchanged."""
    if scope != "tenant":
        return None
    roles = ("EXECUTOR", "ADMIN", "MANAGER", "AUDITOR")
    if not any(ctx.principal.has_role(role) for role in roles):
        raise AppError(ErrorCode.FORBIDDEN, "tenant execution records require an operator role")
    return _tenant_user_ids(ctx)


@router.get("/receipts")
def workbench_receipts(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    scope: str = Query(default="mine", pattern="^(mine|tenant)$"),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    user_ids = _read_scope(ctx, scope)
    page = (
        service.receipts_page(limit=limit, offset=offset, user_ids=user_ids) if user_ids is not None
        else service.receipts_page(limit=limit, offset=offset, user_id=ctx.principal.user_id)
    )
    page["scope"] = scope
    return page


@router.get("/verifications")
def workbench_verifications(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    scope: str = Query(default="mine", pattern="^(mine|tenant)$"),
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, ctx = bundle
    user_ids = _read_scope(ctx, scope)
    page = (
        service.verifications_page(limit=limit, offset=offset, user_ids=user_ids) if user_ids is not None
        else service.verifications_page(limit=limit, offset=offset, user_id=ctx.principal.user_id)
    )
    page["scope"] = scope
    return page


@router.get("/reconcile")
def workbench_reconcile(
    bundle: tuple[WorkbenchService, AuthContext] = Depends(_service),
) -> dict[str, Any]:
    service, _ctx = bundle
    return service.reconcile()