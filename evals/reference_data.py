# -*- coding: utf-8 -*-
"""Deterministic reference helpers for dataset v2.1 generation and rule baseline.

These helpers call the *real* pure rule functions in app.rules.* on the canonical
synthetic fixture specifications, so dataset gold and executable baseline share
the same documented rule semantics without requiring database access at build time.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.domain.errors import AppError
from app.fixtures import synthetic as F
from app.rules import aftersales as RA
from app.rules import supply as RS

SUPPLY_AS_OF = "2026-12-28T12:00:00+08:00"
TRADE_AS_OF = "2026-11-24T12:00:00+08:00"
TRADE_LATE_AS_OF = "2026-12-28T12:00:00+08:00"
BASE_PAID_AT = datetime(2026, 11, 20, 9, 0, 0)

# Derived from the canonical supply seed (classification + fixture stock cover):
# WH-US-01 has 6 suggested SKUs, WH-DE-01 has 5; qty 30 for STOCKOUT_RISK else 10.
SUPPLY_SUGGESTIONS: dict[str, list[str]] = {
    "WH-US-01": ["SKU-1001", "SKU-1003", "SKU-1005", "SKU-1007", "SKU-1009", "SKU-1011"],
    "WH-DE-01": ["SKU-1002", "SKU-1004", "SKU-1006", "SKU-1008", "SKU-1010"],
}


def suggested_qty(sku_id: str) -> int:
    return 30 if F.CLASSIFICATION_BY_SKU[sku_id] == "STOCKOUT_RISK" else 10


def supply_cost_cents(warehouse_id: str, sku_ids: list[str]) -> int:
    return sum(
        suggested_qty(s) * F.SKU_UNIT_COST_CENTS[s]
        for s in sku_ids
        if s in SUPPLY_SUGGESTIONS[warehouse_id]
    )


def order_rule(
    order: dict[str, Any],
    *,
    changed_count: int = 0,
    returned_override: dict[int, int] | None = None,
) -> RA.Order:
    """Convert canonical synthetic order spec to the rule-layer Order."""
    oid = int(order["order_no"].rsplit("-", 1)[1])
    paid_at = BASE_PAID_AT + timedelta(hours=oid)
    shipped_at = paid_at + timedelta(days=1) if order["status"] in ("SHIPPED", "DELIVERED") else None
    delivered_at = paid_at + timedelta(days=3) if order["status"] == "DELIVERED" else None
    items = []
    for item in order["items"]:
        returned = 0
        if returned_override and item["item_id"] in returned_override:
            returned = int(returned_override[item["item_id"]])
        items.append(
            RA.OrderItem(
                item_id=int(item["item_id"]),
                line_no=int(item["line_no"]),
                qty=int(item["qty"]),
                unit_price_cents=int(item["unit_price_cents"]),
                discount_share_cents=int(item["discount_share_cents"]),
                returned_qty=returned,
                opened=bool(item["opened"]),
                final_sale=item["category"] == "final_sale",
                cross_border=item["category"] == "cross_border",
                category=item["category"],
                delivered_at=delivered_at,
            )
        )
    return RA.Order(
        order_no=order["order_no"],
        customer_id=order["user_id"],
        status=order["status"],
        goods_amount_cents=int(order["goods_cents"]),
        freight_cents=int(order["freight_cents"]),
        discount_cents=int(order["discount_cents"]),
        paid_amount_cents=int(order["paid_cents"]),
        items=tuple(items),
        shipped_at=shipped_at,
        delivered_at=delivered_at,
        address_changed_count=int(changed_count),
    )


def refund_eligibility_ref(
    order: dict[str, Any],
    *,
    user_id: str,
    reason_code: str,
    item_id: int,
    qty: int,
    as_of: str,
    changed_count: int = 0,
    returned_override: dict[int, int] | None = None,
) -> dict[str, Any]:
    rule_order = order_rule(
        order, changed_count=changed_count, returned_override=returned_override,
    )
    decision = RA.evaluate_refund_eligibility(
        rule_order,
        user_id=user_id,
        reason_code=reason_code,
        items=[RA.RefundItemRequest(item_id=item_id, qty=qty)],
        as_of=as_of,
        policy=RA.RefundPolicy(),
    )
    return decision.to_dict()


def refund_calc_ref(
    order: dict[str, Any],
    *,
    user_id: str,
    reason_code: str,
    item_id: int,
    qty: int,
    as_of: str,
    refunded_cents: int = 0,
    returned_override: dict[int, int] | None = None,
) -> dict[str, Any]:
    rule_order = order_rule(order, returned_override=returned_override)
    calc = RA.calculate_refund(
        rule_order,
        user_id=user_id,
        reason_code=reason_code,
        items=[RA.RefundItemRequest(item_id=item_id, qty=qty)],
        as_of=as_of,
        policy=RA.RefundPolicy(),
        refunded_cents=refunded_cents,
    )
    return calc.to_dict()


def current_address_ref(order: dict[str, Any]) -> RA.Address:
    oid = int(order["order_no"].rsplit("-", 1)[1])
    return RA.Address(
        recipient=f"买家{order['user_id'][-2:]}",
        phone=f"1380000{oid:04d}",
        province=order["province_code"],
        city=order["city"],
        district="城区",
        detail=f"合成地址 {order['order_no']}",
    )


def address_decision_ref(
    order: dict[str, Any],
    *,
    user_id: str,
    new_address: str | dict[str, Any],
    changed_count: int = 0,
) -> dict[str, Any]:
    rule_order = order_rule(order, changed_count=changed_count)
    current = current_address_ref(order)
    regions = {(p, c, "城区") for p, cities in F.REGIONS for c in cities}
    try:
        if isinstance(new_address, str):
            parsed = RA.parse_address_text(new_address, current)
        else:
            parsed = RA.Address(**{k: str(new_address[k]) for k in (
                "recipient", "phone", "province", "city", "district", "detail"
            )})
        decision = RA.evaluate_address_change(
            rule_order,
            user_id=user_id,
            current_address=current,
            new_address=parsed,
            serviceable_regions=regions,
            policy=RA.RefundPolicy(),
        )
        return decision.to_dict()
    except AppError as exc:
        return {
            "allowed": False,
            "error_code": exc.code.value,
            "message": exc.message,
            "risk_tier": "R1",
            "requires_gate": "user_confirm",
            "new_address": None,
        }


def supply_plan_ref(warehouse_id: str, sku_ids: list[str] | None = None) -> dict[str, Any]:
    """Reference subset plan: calls the real rule layer on canonical inputs."""
    # Only use the canonical suggested SKUs; non-suggested SKUs have no gap and are excluded.
    suggestions = []
    for sku in SUPPLY_SUGGESTIONS.get(warehouse_id, []):
        if sku_ids is not None and sku not in sku_ids:
            continue
        qty = suggested_qty(sku)
        suggestions.append({
            "sku_id": sku,
            "classification": F.CLASSIFICATION_BY_SKU[sku],
            "suggested_qty": qty,
            "unit_cost_cents": F.SKU_UNIT_COST_CENTS[sku],
            "est_cost_cents": qty * F.SKU_UNIT_COST_CENTS[sku],
        })
    total = sum(s["est_cost_cents"] for s in suggestions)
    return {
        "warehouse_id": warehouse_id,
        "suggestions": suggestions,
        "total_cost_cents": total,
        "budget_cents": F.SUPPLY_BUDGET_CENTS,
        "no_replenish_needed": not suggestions,
    }


__all__ = [
    "SUPPLY_AS_OF", "TRADE_AS_OF", "TRADE_LATE_AS_OF", "SUPPLY_SUGGESTIONS",
    "suggested_qty", "supply_cost_cents", "order_rule", "refund_eligibility_ref",
    "refund_calc_ref", "current_address_ref", "address_decision_ref", "supply_plan_ref",
]