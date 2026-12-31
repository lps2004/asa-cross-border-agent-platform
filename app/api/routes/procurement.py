# -*- coding: utf-8 -*-
"""M20 read-only procurement fulfillment routes (overview + PO detail)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import AuthContext, require_auth, resolve_supply_database
from app.domain.errors import AppError, ErrorCode
from app.rules.common import to_local_naive_datetime
from services.supply.procurement import ProcurementFulfillmentService

router = APIRouter(prefix="/api/v1/procurement", tags=["procurement"])


def _validate_as_of(as_of: str | None) -> None:
    if as_of is None:
        return
    try:
        to_local_naive_datetime(as_of)
    except ValueError as exc:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid as_of datetime") from exc


@router.get("/overview")
def procurement_overview(
    warehouse_id: str = Query(..., min_length=1, max_length=64),
    as_of: str | None = Query(default=None, max_length=64),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    _validate_as_of(as_of)
    service = ProcurementFulfillmentService(database=resolve_supply_database(ctx.runtime.database))
    return service.overview(warehouse_id, as_of=as_of)


@router.get("/orders/{po_no}")
def procurement_order_detail(
    po_no: str = Path(..., min_length=1, max_length=32),
    warehouse_id: str | None = Query(default=None, max_length=64),
    as_of: str | None = Query(default=None, max_length=64),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    _validate_as_of(as_of)
    service = ProcurementFulfillmentService(database=resolve_supply_database(ctx.runtime.database))
    po_warehouse = service.order_warehouse(po_no)
    if po_warehouse is None:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"purchase order {po_no} not found")
    if not any(g.matches(warehouse_id=po_warehouse) for g in ctx.principal.grants):
        raise AppError(ErrorCode.FORBIDDEN, "warehouse is outside authorized scope")
    if warehouse_id is not None and warehouse_id != po_warehouse:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"purchase order {po_no} not found")
    return service.order_detail(po_no, warehouse_id=po_warehouse, as_of=as_of)
