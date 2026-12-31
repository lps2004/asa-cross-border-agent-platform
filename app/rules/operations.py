# -*- coding: utf-8 -*-
"""M22 read-only operations overview pure aggregation rules.

Sales data comes from trade paid orders; inventory and SKU facts come from
the verified supply snapshot. The sales window is anchored to trade data's
latest paid_at, while inventory freshness is reported separately so demo data
with different timestamps is never misrepresented as one instant.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import format_db_iso
from app.rules.common import half_up_int, to_local_naive_datetime

DEFAULT_WINDOW_DAYS = 30
MIN_WINDOW_DAYS = 7
MAX_WINDOW_DAYS = 90
PAID_ORDER_STATUSES = ("PAID", "SHIPPED", "DELIVERED")

OPERATIONS_ASSUMPTIONS = [
    "销售口径取自 trade.orders / trade.order_items：仅统计 PAID / SHIPPED / DELIVERED 且 paid_at 非空的订单，排除 CANCELLED。",
    "销售窗口以当前仓库有效已支付订单的最大 paid_at（sales_as_of）为终点向前推 window_days 天；"
    "库存快照时间（inventory_as_of）单独展示，不与销售时间混为同一时刻。",
    "净货款收入 = Σ(qty × unit_price_cents − discount_share_cents)，不含运费；"
    "估算商品成本 = Σ(qty × unit_cost_cents)。",
    "估算毛利 = 净货款收入 − 估算商品成本，未含平台佣金、广告费、物流费与退款金额调整，"
    "不等同于 M6 贡献毛利，仅用于经营辅助判断。",
    "订单行 SKU 通过 supply.skus 的 warehouse_id 归集；无法映射到任何 active SKU 的订单行单独披露，不静默计入。",
]


def validate_window_days(window_days: Any) -> int:
    """Validate window_days as an integer in [7, 90]; reject booleans/strings."""
    if isinstance(window_days, bool) or not isinstance(window_days, int):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "window_days must be an integer between 7 and 90")
    if window_days < MIN_WINDOW_DAYS or window_days > MAX_WINDOW_DAYS:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "window_days must be between 7 and 90")
    return window_days


def ratio_bps(numerator: int, denominator: int) -> int | None:
    """Return numerator/denominator in basis points (half-up), or None if denominator <= 0."""
    if denominator <= 0:
        return None
    if numerator >= 0:
        return half_up_int(int(numerator) * 10000, int(denominator))
    return -half_up_int((-int(numerator)) * 10000, int(denominator))


def _parse_paid_at(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        return to_local_naive_datetime(value)
    except (TypeError, ValueError):
        return None


def _iso(value: datetime | None) -> str | None:
    return format_db_iso(value) if value is not None else None


def _item_available_qty(item: dict[str, Any]) -> int:
    if item.get("available_qty") is not None:
        return int(item["available_qty"])
    on_hand = int(item.get("on_hand_qty") or 0)
    reserved = int(item.get("reserved_qty") or 0)
    in_transit = int(item.get("in_transit_qty") or 0)
    return max(0, on_hand - reserved) + in_transit


def _empty_product(item: dict[str, Any], warehouse_id: str) -> dict[str, Any]:
    return {
        "sku_id": str(item["sku_id"]),
        "title": str(item.get("title") or ""),
        "category": str(item.get("category") or ""),
        "warehouse_id": warehouse_id,
        "supplier_id": item.get("supplier_id"),
        "unit_cost_cents": item.get("unit_cost_cents"),
        "units_sold": 0,
        "returned_units": 0,
        "return_rate_bps": None,
        "net_goods_revenue_cents": 0,
        "estimated_goods_cost_cents": 0,
        "estimated_gross_margin_cents": 0,
        "estimated_gross_margin_rate_bps": None,
        "on_hand_qty": int(item.get("on_hand_qty") or 0),
        "reserved_qty": int(item.get("reserved_qty") or 0),
        "in_transit_qty": int(item.get("in_transit_qty") or 0),
        "available_qty": _item_available_qty(item),
        "data_gaps": ["NO_SALES_IN_WINDOW"],
        "citations": [
            f"inventory:{item['sku_id']}:on_hand_qty",
            f"inventory:{item['sku_id']}:available_qty",
        ],
    }


def build_overview_payload(
    *,
    warehouse_id: str,
    snapshot: dict[str, Any],
    items: list[dict[str, Any]],
    trade_rows: list[dict[str, Any]],
    all_sku_ids: set[str],
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict[str, Any]:
    """Build deterministic overview response from raw snapshot/items/trade rows."""
    window_days = validate_window_days(window_days)
    warehouse_sku_ids = {str(item["sku_id"]) for item in items}

    valid_rows: list[dict[str, Any]] = []
    unmapped_rows: list[dict[str, Any]] = []
    for raw in trade_rows:
        status = str(raw.get("status") or "").upper()
        if status not in PAID_ORDER_STATUSES:
            continue
        paid_at = _parse_paid_at(raw.get("paid_at"))
        if paid_at is None:
            continue
        row = dict(raw)
        row["_paid_at_dt"] = paid_at
        row["_net_revenue_cents"] = (
            int(row.get("qty") or 0) * int(row.get("unit_price_cents") or 0)
            - int(row.get("discount_share_cents") or 0)
        )
        sku = str(row.get("sku") or "")
        if sku not in all_sku_ids:
            unmapped_rows.append(row)
            continue
        if sku in warehouse_sku_ids:
            valid_rows.append(row)

    sales_as_of = max((r["_paid_at_dt"] for r in valid_rows), default=None)
    window_start = sales_as_of - timedelta(days=window_days) if sales_as_of is not None else None
    window_rows = [
        r for r in valid_rows
        if sales_as_of is not None and window_start is not None
        and window_start <= r["_paid_at_dt"] <= sales_as_of
    ]

    by_sku: dict[str, list[dict[str, Any]]] = {sku: [] for sku in warehouse_sku_ids}
    for row in window_rows:
        by_sku[str(row["sku"])].append(row)

    product_rows: list[dict[str, Any]] = []
    missing_cost_skus: list[str] = []
    missing_cost_revenue = 0
    for item in items:
        sku_id = str(item["sku_id"])
        rows = by_sku.get(sku_id, [])
        if not rows:
            product_rows.append(_empty_product(item, warehouse_id))
            continue
        units = sum(int(r.get("qty") or 0) for r in rows)
        returned = sum(int(r.get("returned_qty") or 0) for r in rows)
        revenue = sum(int(r["_net_revenue_cents"]) for r in rows)
        cost_cents = item.get("unit_cost_cents")
        gaps: list[str] = []
        if cost_cents is None:
            estimated_cost: int | None = None
            margin: int | None = None
            margin_rate: int | None = None
            missing_cost_skus.append(sku_id)
            missing_cost_revenue += revenue
            gaps.append("MISSING_UNIT_COST")
        else:
            estimated_cost = units * int(cost_cents)
            margin = revenue - estimated_cost
            margin_rate = ratio_bps(margin, revenue) if revenue > 0 else None
        product_rows.append({
            "sku_id": sku_id,
            "title": str(item.get("title") or ""),
            "category": str(item.get("category") or ""),
            "warehouse_id": warehouse_id,
            "supplier_id": item.get("supplier_id"),
            "unit_cost_cents": item.get("unit_cost_cents"),
            "units_sold": units,
            "returned_units": returned,
            "return_rate_bps": ratio_bps(returned, units),
            "net_goods_revenue_cents": revenue,
            "estimated_goods_cost_cents": estimated_cost,
            "estimated_gross_margin_cents": margin,
            "estimated_gross_margin_rate_bps": margin_rate,
            "on_hand_qty": int(item.get("on_hand_qty") or 0),
            "reserved_qty": int(item.get("reserved_qty") or 0),
            "in_transit_qty": int(item.get("in_transit_qty") or 0),
            "available_qty": _item_available_qty(item),
            "data_gaps": gaps,
            "citations": [
                f"operations:{warehouse_id}:{sku_id}:sales",
                f"inventory:{sku_id}:on_hand_qty",
            ],
        })

    product_rows.sort(key=lambda p: (-int(p["net_goods_revenue_cents"]), -int(p["units_sold"]), p["sku_id"]))

    orders_count = len({int(r["order_id"]) for r in window_rows if r.get("order_id") is not None})
    units_sold = sum(int(p["units_sold"]) for p in product_rows)
    returned_units = sum(int(p["returned_units"]) for p in product_rows)
    net_revenue = sum(int(p["net_goods_revenue_cents"]) for p in product_rows)
    has_missing_cost = bool(missing_cost_skus)
    if has_missing_cost:
        estimated_goods_cost: int | None = None
        estimated_margin: int | None = None
        estimated_margin_rate: int | None = None
    else:
        estimated_goods_cost = sum(int(p["estimated_goods_cost_cents"] or 0) for p in product_rows)
        estimated_margin = net_revenue - estimated_goods_cost
        estimated_margin_rate = ratio_bps(estimated_margin, net_revenue) if net_revenue > 0 else None

    data_gaps: list[str] = []
    if unmapped_rows:
        unmapped_revenue = sum(int(r["_net_revenue_cents"]) for r in unmapped_rows)
        data_gaps.append(
            f"UNMAPPED_SKU_LINES: {len(unmapped_rows)} 条有效已支付订单行无法映射到任何 active SKU，"
            f"未计入当前仓库汇总（涉及净货款 {unmapped_revenue} 分）。"
        )
    if has_missing_cost:
        data_gaps.append(
            "MISSING_UNIT_COST: 部分有销售的 SKU 缺少单位成本，未计算估算商品成本与估算毛利："
            + ",".join(sorted(missing_cost_skus))
            + "。"
        )
    if sales_as_of is None:
        data_gaps.append("NO_SALES_IN_WINDOW: 当前仓库暂无有效已支付订单。")

    summary = {
        "product_count": len(product_rows),
        "orders_count": orders_count,
        "units_sold": units_sold,
        "returned_units": returned_units,
        "return_rate_bps": ratio_bps(returned_units, units_sold),
        "net_goods_revenue_cents": net_revenue,
        "average_order_value_cents": half_up_int(net_revenue, orders_count) if orders_count > 0 else None,
        "estimated_goods_cost_cents": estimated_goods_cost,
        "estimated_gross_margin_cents": estimated_margin,
        "estimated_gross_margin_rate_bps": estimated_margin_rate,
    }
    data_freshness = {
        "sales_as_of": _iso(sales_as_of),
        "sales_window_start": _iso(window_start),
        "sales_window_end": _iso(sales_as_of),
        "inventory_as_of": snapshot.get("as_of"),
        "supply_snapshot_version": int(snapshot.get("snapshot_version") or 0),
        "supply_snapshot_hash": str(snapshot.get("snapshot_hash") or ""),
    }
    citations: list[str] = [
        f"snapshot:{int(snapshot.get('snapshot_version') or 0)}:supply",
        f"operations:{warehouse_id}:sales:{window_days}d",
    ]
    for p in product_rows:
        citations.extend(p["citations"])
    citations = list(dict.fromkeys(citations))

    return {
        "warehouse_id": warehouse_id,
        "warehouse_name": snapshot.get("warehouse_name") or warehouse_id,
        "as_of": snapshot.get("as_of"),
        "snapshot_version": int(snapshot.get("snapshot_version") or 0),
        "snapshot_hash": str(snapshot.get("snapshot_hash") or ""),
        "window_days": window_days,
        "data_freshness": data_freshness,
        "summary": summary,
        "products": product_rows,
        "unmapped_line_count": len(unmapped_rows),
        "unmapped_revenue_cents": sum(int(r["_net_revenue_cents"]) for r in unmapped_rows),
        "missing_cost_sku_ids": sorted(missing_cost_skus),
        "missing_cost_revenue_cents": missing_cost_revenue,
        "data_gaps": data_gaps,
        "assumptions": list(OPERATIONS_ASSUMPTIONS),
        "citations": citations,
    }
