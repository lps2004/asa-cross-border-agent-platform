# -*- coding: utf-8 -*-
"""Fulfillment risk rules (M6) — pure deterministic code, no I/O."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

from app.rules.common import to_local_naive_datetime

CANCELLED_STATUSES = {"CANCELLED", "CANCELED", "VOID", "CLOSED_CANCELLED"}
SHIPPED_STATUSES = {"SHIPPED", "OUTBOUND", "DISPATCHED", "DELIVERED", "IN_TRANSIT"}


def _order_id(order: Mapping[str, Any]) -> str:
    oid = order.get("order_id") or order.get("order_no")
    if not oid:
        raise ValueError("order must contain order_id or order_no")
    return str(oid)


def _promise(order: Mapping[str, Any]) -> datetime | None:
    raw = order.get("promise_at") or order.get("promised_at") or order.get("promised_delivery_at")
    if raw in (None, ""):
        return None
    return to_local_naive_datetime(raw)


def evaluate_fulfillment_risk(
    orders: Iterable[Mapping[str, Any]],
    as_of: datetime | str,
    *,
    outbound_by_order: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """List non-cancelled orders whose promise time passed while WMS has not shipped."""
    as_of_dt = to_local_naive_datetime(as_of)
    outbound = dict(outbound_by_order or {})
    excluded_cancelled: list[str] = []
    normal_pending: list[str] = []
    risks: list[dict[str, Any]] = []
    evaluated = 0
    for order in orders:
        oid = _order_id(order)
        order_status = str(order.get("status") or "PAID").upper()
        out = dict(outbound.get(oid) or {})
        outbound_status = str(out.get("status") or "").upper()
        if order_status in CANCELLED_STATUSES or outbound_status in CANCELLED_STATUSES:
            excluded_cancelled.append(oid)
            continue
        evaluated += 1
        shipped = bool(
            out.get("shipped_at") or out.get("outbound_at")
            or outbound_status in SHIPPED_STATUSES
            or order.get("shipped_at")
            or order_status == "SHIPPED"
        )
        promise = _promise(order)
        if shipped:
            continue
        if promise is None:
            normal_pending.append(oid)
            continue
        if promise < as_of_dt:
            overdue_hours = (as_of_dt - promise).total_seconds() / 3600.0
            risks.append({
                "order_id": oid,
                "reason_code": "PROMISE_BREACH_NOT_SHIPPED",
                "promise_at": promise.isoformat(sep=" "),
                "overdue_hours": round(overdue_hours, 2),
                "severity": "HIGH" if overdue_hours > 24 else "MEDIUM",
                "warehouse_id": order.get("warehouse_id") or out.get("warehouse_id"),
                "carrier": order.get("carrier") or out.get("carrier"),
            })
        else:
            normal_pending.append(oid)
    risks.sort(key=lambda r: (-r["overdue_hours"], r["order_id"]))
    return {
        "as_of": as_of_dt.isoformat(sep=" "),
        "evaluated": evaluated,
        "excluded_cancelled": excluded_cancelled,
        "normal_pending": normal_pending,
        "risks": risks,
        "risk_count": len(risks),
    }