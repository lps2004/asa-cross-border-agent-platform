# -*- coding: utf-8 -*-
"""M22 contract: operations overview response shape, types and read-only guarantees."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}

TOP_KEYS = {
    "warehouse_id", "warehouse_name", "as_of", "snapshot_version", "snapshot_hash", "window_days",
    "data_freshness", "summary", "products", "unmapped_line_count", "unmapped_revenue_cents",
    "missing_cost_sku_ids", "missing_cost_revenue_cents", "data_gaps", "assumptions", "citations",
}
FRESHNESS_KEYS = {
    "sales_as_of", "sales_window_start", "sales_window_end", "inventory_as_of",
    "supply_snapshot_version", "supply_snapshot_hash",
}
SUMMARY_KEYS = {
    "product_count", "orders_count", "units_sold", "returned_units", "return_rate_bps",
    "net_goods_revenue_cents", "average_order_value_cents", "estimated_goods_cost_cents",
    "estimated_gross_margin_cents", "estimated_gross_margin_rate_bps",
}
PRODUCT_KEYS = {
    "sku_id", "title", "category", "warehouse_id", "supplier_id", "units_sold", "returned_units",
    "return_rate_bps", "net_goods_revenue_cents", "estimated_goods_cost_cents",
    "estimated_gross_margin_cents", "estimated_gross_margin_rate_bps", "on_hand_qty",
    "reserved_qty", "in_transit_qty", "available_qty", "data_gaps", "citations",
}
FORBIDDEN_WRITE_KEYS = {
    "change_id", "staged", "applied", "write_actions", "approval", "purchase_order",
    "shipping_order", "execution_id", "mutation_receipt",
}


def _walk_keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _walk_keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _walk_keys(inner)


def test_operations_overview_contract(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01&window_days=30", headers=H_2001)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert TOP_KEYS <= set(body.keys())
    assert FRESHNESS_KEYS <= set(body["data_freshness"].keys())
    assert SUMMARY_KEYS <= set(body["summary"].keys())
    assert body["window_days"] == 30
    assert isinstance(body["products"], list) and body["products"]
    assert isinstance(body["data_gaps"], list) and all(isinstance(g, str) for g in body["data_gaps"])
    assert isinstance(body["assumptions"], list) and len(body["assumptions"]) >= 4
    assert isinstance(body["citations"], list) and body["citations"]
    assert all(isinstance(c, str) and c for c in body["citations"])
    assert len(body["citations"]) == len(set(body["citations"]))

    revenues = []
    for p in body["products"]:
        assert PRODUCT_KEYS <= set(p.keys())
        assert isinstance(p["sku_id"], str) and p["sku_id"]
        assert p["warehouse_id"] == "WH-US-01"
        assert isinstance(p["units_sold"], int) and p["units_sold"] >= 0
        assert isinstance(p["net_goods_revenue_cents"], int)
        assert isinstance(p["estimated_gross_margin_cents"], int)
        assert p["available_qty"] == max(0, p["on_hand_qty"] - p["reserved_qty"]) + p["in_transit_qty"]
        assert isinstance(p["data_gaps"], list)
        assert isinstance(p["citations"], list) and p["citations"]
        revenues.append(p["net_goods_revenue_cents"])
    assert revenues == sorted(revenues, reverse=True)

    summary = body["summary"]
    assert summary["product_count"] == len(body["products"])
    assert summary["units_sold"] == sum(p["units_sold"] for p in body["products"])
    assert summary["returned_units"] == sum(p["returned_units"] for p in body["products"])
    assert summary["net_goods_revenue_cents"] == sum(p["net_goods_revenue_cents"] for p in body["products"])
    assert summary["estimated_gross_margin_cents"] == (
        summary["net_goods_revenue_cents"] - summary["estimated_goods_cost_cents"]
    )
    assert body["data_freshness"]["sales_as_of"] != body["data_freshness"]["inventory_as_of"]
    assert all(key not in FORBIDDEN_WRITE_KEYS for key in _walk_keys(body))
