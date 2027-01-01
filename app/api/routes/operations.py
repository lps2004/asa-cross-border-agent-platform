# -*- coding: utf-8 -*-
"""M22/M23 read-only operations routes: overview, product selection, competitor diff."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import (
    AuthContext,
    require_auth,
    resolve_supply_database,
    resolve_trade_database,
)
from services.operations.service import OperationsService

router = APIRouter(prefix="/api/v1/operations", tags=["operations"])


@router.get("/overview")
def operations_overview(
    warehouse_id: str = Query(..., min_length=1, max_length=64),
    window_days: int = Query(default=30, ge=7, le=90),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    service = OperationsService(
        supply_database=resolve_supply_database(ctx.runtime.database),
        trade_database=resolve_trade_database(ctx.runtime.database),
    )
    return service.overview(warehouse_id, window_days=window_days)


@router.get("/selection")
def operations_selection(
    warehouse_id: str = Query(..., min_length=1, max_length=64),
    window_days: int = Query(default=30, ge=7, le=90),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    service = OperationsService(
        supply_database=resolve_supply_database(ctx.runtime.database),
        trade_database=resolve_trade_database(ctx.runtime.database),
    )
    return service.selection(
        warehouse_id,
        tenant_id=ctx.principal.tenant_id,
        env_id=ctx.env_id,
        window_days=window_days,
    )


@router.get("/competitor-diff")
def operations_competitor_diff(
    warehouse_id: str = Query(..., min_length=1, max_length=64),
    window_days: int = Query(default=30, ge=7, le=90),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    service = OperationsService(
        supply_database=resolve_supply_database(ctx.runtime.database),
        trade_database=resolve_trade_database(ctx.runtime.database),
    )
    return service.competitor_diff(
        warehouse_id,
        tenant_id=ctx.principal.tenant_id,
        env_id=ctx.env_id,
        window_days=window_days,
    )
