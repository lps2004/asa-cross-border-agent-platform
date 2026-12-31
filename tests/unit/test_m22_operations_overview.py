# -*- coding: utf-8 -*-
"""M22 unit: pure operations overview aggregation rules and window anchoring."""
from __future__ import annotations

from datetime import datetime

import pytest

from app.domain.errors import AppError, ErrorCode
from app.rules.operations import (
    DEFAULT_WINDOW_DAYS,
    MAX_WINDOW_DAYS,
    MIN_WINDOW_DAYS,
    build_overview_payload,
    ratio_bps,
    validate_window_days,
)


def _snapshot():
    return {
        "warehouse_id": "WH-US-01",
        "warehouse_name": "美国合成仓",
        "as_of": "2026-12-28T12:00:00+08:00",
        "snapshot_version": 1,
        "snapshot_hash": "a" * 64,
    }


def _items():
    return [
        {
            "sku_id": "SKU-1001", "title": "合成商品 SKU-1001", "category": "apparel",
            "warehouse_id": "WH-US-01", "unit_cost_cents": 500,
            "on_hand_qty": 10, "reserved_qty": 2, "in_transit_qty": 3,
            "frozen_qty": 0, "unusable_qty": 0, "available_qty": 11, "sellable_qty": 8,
        },
        {
            "sku_id": "SKU-1002", "title": "合成商品 SKU-1002", "category": "electronics",
            "warehouse_id": "WH-US-01", "unit_cost_cents": 800,
            "on_hand_qty": 5, "reserved_qty": 0, "in_transit_qty": 0,
            "frozen_qty": 0, "unusable_qty": 0, "available_qty": 5, "sellable_qty": 5,
        },
    ]


def _row(order_id, paid_at, sku, qty, price, discount, *, returned=0, status="PAID"):
    return {
        "order_id": order_id, "order_no": f"SO-2026-{order_id:04d}", "status": status,
        "paid_at": paid_at, "sku": sku, "title": f"trade title {sku}", "category": "apparel",
        "qty": qty, "unit_price_cents": price, "discount_share_cents": discount,
        "returned_qty": returned,
    }


def _rows():
    return [
        _row(1, "2026-11-20 09:00:00", "SKU-1001", 2, 1000, 100),
        _row(2, "2026-12-01 10:00:00", "SKU-1001", 1, 1000, 0, returned=1, status="DELIVERED"),
        _row(3, "2026-12-02 10:00:00", "SKU-1001", 5, 1000, 0, status="CANCELLED"),
        _row(4, "2026-12-10 10:00:00", "SKU-1002", 1, 2000, 200),
        _row(5, "2026-12-11 10:00:00", "SKU-9999", 1, 500, 0),
        _row(6, "2026-12-12 10:00:00", "SKU-2001", 2, 1000, 0),
        _row(7, None, "SKU-1001", 9, 1000, 0, status="PAID"),
    ]


def test_window_days_validation_bounds():
    assert DEFAULT_WINDOW_DAYS == 30
    assert MIN_WINDOW_DAYS == 7 and MAX_WINDOW_DAYS == 90
    assert validate_window_days(7) == 7
    assert validate_window_days(30) == 30
    assert validate_window_days(90) == 90
    for bad in (6, 91, 0, -1, True, "30"):
        with pytest.raises(AppError) as exc:
            validate_window_days(bad)  # type: ignore[arg-type]
        assert exc.value.code == ErrorCode.INVALID_ARGUMENT


def test_ratio_bps_rounds_half_up_and_handles_zero_denominator():
    assert ratio_bps(1, 3) == 3333
    assert ratio_bps(2, 3) == 6667
    assert ratio_bps(0, 5) == 0
    assert ratio_bps(-1, 3) == -3333
    assert ratio_bps(-2, 3) == -6667
    assert ratio_bps(5, 0) is None
    assert ratio_bps(5, -1) is None


def test_overview_anchors_sales_window_and_excludes_cancelled_and_unmapped():
    data = build_overview_payload(
        warehouse_id="WH-US-01",
        snapshot=_snapshot(),
        items=_items(),
        trade_rows=_rows(),
        all_sku_ids={"SKU-1001", "SKU-1002", "SKU-2001"},
        window_days=30,
    )

    assert data["warehouse_id"] == "WH-US-01"
    assert data["window_days"] == 30
    freshness = data["data_freshness"]
    # sales_as_of is anchored to trade paid_at, independent from inventory snapshot as_of.
    assert freshness["sales_as_of"] == "2026-12-10T10:00:00.000"
    assert freshness["sales_window_start"] == "2026-11-10T10:00:00.000"
    assert freshness["sales_window_end"] == "2026-12-10T10:00:00.000"
    assert freshness["inventory_as_of"] == "2026-12-28T12:00:00+08:00"
    assert freshness["supply_snapshot_version"] == 1

    summary = data["summary"]
    assert summary["orders_count"] == 3
    assert summary["units_sold"] == 4
    assert summary["returned_units"] == 1
    assert summary["return_rate_bps"] == 2500
    assert summary["net_goods_revenue_cents"] == 4700
    assert summary["average_order_value_cents"] == 1567
    assert summary["estimated_goods_cost_cents"] == 2300
    assert summary["estimated_gross_margin_cents"] == 2400
    assert summary["estimated_gross_margin_rate_bps"] == 5106

    # Unmapped trade line is disclosed, never folded into the warehouse summary.
    assert data["unmapped_line_count"] == 1
    assert data["unmapped_revenue_cents"] == 500
    assert any("UNMAPPED_SKU_LINES" in gap for gap in data["data_gaps"])

    products = {p["sku_id"]: p for p in data["products"]}
    p1 = products["SKU-1001"]
    assert p1["units_sold"] == 3 and p1["returned_units"] == 1
    assert p1["return_rate_bps"] == 3333
    assert p1["net_goods_revenue_cents"] == 2900
    assert p1["estimated_goods_cost_cents"] == 1500
    assert p1["estimated_gross_margin_cents"] == 1400
    assert p1["estimated_gross_margin_rate_bps"] == 4828
    assert p1["on_hand_qty"] == 10 and p1["reserved_qty"] == 2 and p1["in_transit_qty"] == 3
    assert p1["available_qty"] == 11
    assert p1["title"] == "合成商品 SKU-1001" and p1["category"] == "apparel"
    assert p1["data_gaps"] == []

    p2 = products["SKU-1002"]
    assert p2["units_sold"] == 1 and p2["net_goods_revenue_cents"] == 1800
    assert p2["estimated_gross_margin_cents"] == 1000
    # Sorted by net revenue desc.
    assert data["products"][0]["sku_id"] == "SKU-1001"
    assert data["products"][1]["sku_id"] == "SKU-1002"
    assert data["assumptions"] and data["citations"]


def test_overview_window_days_recomputes_from_sales_as_of():
    data = build_overview_payload(
        warehouse_id="WH-US-01",
        snapshot=_snapshot(),
        items=_items(),
        trade_rows=_rows(),
        all_sku_ids={"SKU-1001", "SKU-1002", "SKU-2001"},
        window_days=7,
    )
    # sales_as_of remains 2026-12-10 10:00; 7-day start is 2026-12-03 10:00,
    # so the 2026-11-20 and 2026-12-01 orders fall out while 12-10 remains.
    assert data["data_freshness"]["sales_window_start"] == "2026-12-03T10:00:00.000"
    summary = data["summary"]
    assert summary["orders_count"] == 1
    assert summary["units_sold"] == 1
    assert summary["net_goods_revenue_cents"] == 1800
    products = {p["sku_id"]: p for p in data["products"]}
    assert products["SKU-1001"]["units_sold"] == 0
    assert "NO_SALES_IN_WINDOW" in products["SKU-1001"]["data_gaps"]
    assert products["SKU-1002"]["units_sold"] == 1


def test_overview_empty_sales_returns_zero_rows_and_no_fake_timestamps():
    data = build_overview_payload(
        warehouse_id="WH-US-01",
        snapshot=_snapshot(),
        items=_items(),
        trade_rows=[],
        all_sku_ids={"SKU-1001", "SKU-1002"},
        window_days=30,
    )
    assert data["data_freshness"]["sales_as_of"] is None
    assert data["data_freshness"]["sales_window_start"] is None
    assert data["data_freshness"]["sales_window_end"] is None
    assert data["data_freshness"]["inventory_as_of"] == "2026-12-28T12:00:00+08:00"
    summary = data["summary"]
    assert summary["orders_count"] == 0 and summary["units_sold"] == 0
    assert summary["average_order_value_cents"] is None
    assert summary["estimated_gross_margin_rate_bps"] is None
    assert len(data["products"]) == 2
    for p in data["products"]:
        assert p["units_sold"] == 0 and p["net_goods_revenue_cents"] == 0
        assert p["estimated_gross_margin_rate_bps"] is None
        assert "NO_SALES_IN_WINDOW" in p["data_gaps"]


def test_overview_missing_cost_marks_margin_incomplete_instead_of_fabricating():
    items = _items()
    items[0]["unit_cost_cents"] = None
    data = build_overview_payload(
        warehouse_id="WH-US-01",
        snapshot=_snapshot(),
        items=items,
        trade_rows=[_row(1, "2026-12-10 10:00:00", "SKU-1001", 2, 1000, 0)],
        all_sku_ids={"SKU-1001", "SKU-1002"},
        window_days=30,
    )
    p1 = {p["sku_id"]: p for p in data["products"]}["SKU-1001"]
    assert p1["net_goods_revenue_cents"] == 2000
    assert p1["estimated_goods_cost_cents"] is None
    assert p1["estimated_gross_margin_cents"] is None
    assert p1["estimated_gross_margin_rate_bps"] is None
    assert any("MISSING_UNIT_COST" in gap for gap in p1["data_gaps"])
    summary = data["summary"]
    assert summary["estimated_gross_margin_cents"] is None
    assert summary["estimated_gross_margin_rate_bps"] is None
    assert any("MISSING_UNIT_COST" in gap for gap in data["data_gaps"])


def test_overview_ignores_non_paid_or_missing_paid_at_rows_and_handles_datetime_objects():
    data = build_overview_payload(
        warehouse_id="WH-US-01",
        snapshot=_snapshot(),
        items=_items(),
        trade_rows=[
            _row(1, datetime(2026, 12, 10, 10, 0), "SKU-1001", 2, 1000, 100, status="SHIPPED"),
            _row(2, datetime(2026, 12, 10, 11, 0), "SKU-1001", 3, 1000, 0, status="CANCELLED"),
            _row(3, datetime(2026, 12, 10, 12, 0), "SKU-1001", 4, 1000, 0, status="PAID"),
        ],
        all_sku_ids={"SKU-1001"},
        window_days=30,
    )
    assert data["summary"]["orders_count"] == 2
    assert data["summary"]["units_sold"] == 6
    assert data["summary"]["net_goods_revenue_cents"] == 5900  # 2*1000-100 + 4*1000
