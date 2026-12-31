# -*- coding: utf-8 -*-
"""M14-T2 read-only replenishment workbench route (SP-2027-01-v2)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import AuthContext, require_auth, resolve_supply_database
from app.domain.errors import AppError, ErrorCode
from app.execution.replan import build_replan_diff, load_change_for_replan
from app.rules.common import to_local_naive_datetime
from services.supply.service import SupplyService

router = APIRouter(prefix="/api/v1/replenishment", tags=["replenishment"])


@router.get("/plan")
def replenishment_plan(
    warehouse_id: str = Query(..., min_length=1, max_length=64),
    as_of: str | None = Query(default=None, max_length=64),
    compare_change_id: str | None = Query(default=None, max_length=64),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    if as_of is not None:
        try:
            to_local_naive_datetime(as_of)
        except ValueError as exc:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid as_of datetime") from exc
    plan = SupplyService(database=resolve_supply_database(ctx.runtime.database)).replenishment_workbench(
        warehouse_id, as_of=as_of,
    )
    if compare_change_id is not None:
        row = load_change_for_replan(ctx, compare_change_id)
        if str((parse_payload(row) or {}).get("warehouse_id")) != warehouse_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "compare_change_id warehouse mismatch")
        plan["replan_diff"] = build_replan_diff(row, plan)
    return plan


def parse_payload(row: dict[str, Any]) -> dict[str, Any]:
    from app.decisions.gate_ledger import parse_json

    return parse_json(row.get("payload_json")) or {}