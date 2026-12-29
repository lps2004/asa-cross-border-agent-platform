# -*- coding: utf-8 -*-
"""VOC complaint-rate rules (M6): unique complaint orders / signed orders; incomplete packages block."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Mapping

from app.rules.common import to_local_naive_datetime


def _oid(item: Any) -> str:
    if isinstance(item, Mapping):
        return str(item.get("order_id") or item.get("order_no") or "")
    return str(item)


def _in_window(signed_at: Any, start: Any, end: Any) -> bool:
    if signed_at in (None, ""):
        return start is None and end is None
    dt = to_local_naive_datetime(signed_at)
    if start is not None:
        s = to_local_naive_datetime(start)
        if isinstance(start, date) and not isinstance(start, datetime):
            s = datetime(start.year, start.month, start.day)
        if dt < s:
            return False
    if end is not None:
        e = to_local_naive_datetime(end)
        if isinstance(end, date) and not isinstance(end, datetime):
            e = datetime(end.year, end.month, end.day, 23, 59, 59, 999999)
        if dt > e:
            return False
    return True


def compute_voc_complaint_rate(
    signed_orders: Iterable[Any],
    complaints: Iterable[Any],
    *,
    internal_tickets: Iterable[Any] | None = None,
    window_start: Any = None,
    window_end: Any = None,
    packages_complete: bool = True,
) -> dict[str, Any]:
    """Rate = distinct complained signed orders / signed orders in window; internal tickets never add numerator."""
    signed_ids: list[str] = []
    seen_signed: set[str] = set()
    for item in signed_orders:
        oid = _oid(item)
        if not oid or oid in seen_signed:
            continue
        signed_at = item.get("signed_at") if isinstance(item, Mapping) else None
        if not _in_window(signed_at, window_start, window_end):
            continue
        seen_signed.add(oid)
        signed_ids.append(oid)

    if not packages_complete:
        return {
            "status": "BLOCKED",
            "error_code": "DATA_INCOMPLETE",
            "reason": "MULTI_PACKAGE_INCOMPLETE",
            "signed_orders": len(signed_ids),
            "complaint_orders": None,
            "rate": None,
            "rate_percent": None,
            "internal_tickets_ignored": len(list(internal_tickets or [])),
        }
    if not signed_ids:
        return {
            "status": "BLOCKED",
            "error_code": "DATA_INCOMPLETE",
            "reason": "NO_SIGNED_ORDERS",
            "signed_orders": 0,
            "complaint_orders": 0,
            "rate": None,
            "rate_percent": None,
            "internal_tickets_ignored": len(list(internal_tickets or [])),
        }

    complaint_ids: set[str] = set()
    for item in complaints:
        oid = _oid(item)
        if isinstance(item, Mapping):
            status = str(item.get("status") or "OPEN").upper()
            if status in {"CANCELLED", "INVALID", "SPAM", "DISMISSED"}:
                continue
            if item.get("source") and str(item["source"]).upper() == "INTERNAL_TICKET":
                continue
        if oid in seen_signed:
            complaint_ids.add(oid)

    rate = (Decimal(len(complaint_ids)) / Decimal(len(signed_ids))).quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_UP,
    )
    percent = (Decimal(len(complaint_ids)) * Decimal(100) / Decimal(len(signed_ids))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP,
    )
    return {
        "status": "OK",
        "signed_orders": len(signed_ids),
        "complaint_orders": len(complaint_ids),
        "complaint_order_ids": sorted(complaint_ids),
        "rate": rate,
        "rate_percent": percent,
        "internal_tickets_ignored": len(list(internal_tickets or [])),
    }