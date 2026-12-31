# -*- coding: utf-8 -*-
"""M22 integration: read-only operations overview API, scope guards and reconciliation."""
from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.infrastructure.util import format_db_iso
from app.rules.common import to_local_naive_datetime
from services.supply.service import SupplyService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}


def _table_counts(db: str) -> dict[str, int]:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW TABLES")
            tables = [row[0] for row in cur.fetchall()]
            counts: dict[str, int] = {}
            for table in tables:
                cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
                counts[table] = int(cur.fetchone()[0])
            return counts
    finally:
        conn.close()


def _expected_for_warehouse(supply_db: str, trade_db: str, warehouse_id: str, window_days: int = 30) -> dict:
    conn = connect_root(supply_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT sku_id, unit_cost_cents FROM skus WHERE warehouse_id=%s AND active=1", (warehouse_id,))
            sku_cost = {row[0]: int(row[1]) for row in cur.fetchall()}
    finally:
        conn.close()
    conn = connect_root(trade_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT o.id AS order_id, o.status, o.paid_at, oi.sku, oi.qty, oi.unit_price_cents, "
                "oi.discount_share_cents, oi.returned_qty "
                "FROM orders o JOIN order_items oi ON oi.order_id=o.id "
                "WHERE o.status IN ('PAID','SHIPPED','DELIVERED') AND o.paid_at IS NOT NULL"
            )
            cols = [
                "order_id", "status", "paid_at", "sku", "qty", "unit_price_cents",
                "discount_share_cents", "returned_qty",
            ]
            rows = [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        conn.close()
    paid_times = [to_local_naive_datetime(r["paid_at"]) for r in rows if r["sku"] in sku_cost]
    sales_as_of = max(paid_times) if paid_times else None
    start = sales_as_of - timedelta(days=window_days) if sales_as_of else None
    window_rows = [
        r for r in rows
        if r["sku"] in sku_cost and sales_as_of is not None and start is not None
        and start <= to_local_naive_datetime(r["paid_at"]) <= sales_as_of
    ]
    revenue = sum(
        int(r["qty"]) * int(r["unit_price_cents"]) - int(r["discount_share_cents"]) for r in window_rows
    )
    units = sum(int(r["qty"]) for r in window_rows)
    returned = sum(int(r["returned_qty"]) for r in window_rows)
    cost = sum(int(r["qty"]) * sku_cost[r["sku"]] for r in window_rows)
    return {
        "sales_as_of": format_db_iso(sales_as_of) if sales_as_of else None,
        "window_start": format_db_iso(start) if start else None,
        "orders_count": len({r["order_id"] for r in window_rows}),
        "units_sold": units,
        "returned_units": returned,
        "net_goods_revenue_cents": revenue,
        "estimated_goods_cost_cents": cost,
        "estimated_gross_margin_cents": revenue - cost,
        "sku_count": len(sku_cost),
    }


def test_operations_overview_reconciles_with_trade_and_supply_snapshot(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01", headers=H_2001)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    expected = _expected_for_warehouse(m4_env["supply_db"], m4_env["trade_db"], "WH-US-01", 30)
    assert body["warehouse_id"] == "WH-US-01" and body["window_days"] == 30
    assert len(body["products"]) == expected["sku_count"] == 8
    assert all(p["warehouse_id"] == "WH-US-01" for p in body["products"])
    freshness = body["data_freshness"]
    assert freshness["sales_as_of"] == expected["sales_as_of"]
    assert freshness["sales_window_start"] == expected["window_start"]
    assert freshness["sales_window_end"] == expected["sales_as_of"]
    supply_snapshot = SupplyService(database=m4_env["supply_db"]).get_snapshot("WH-US-01")
    assert freshness["inventory_as_of"] == supply_snapshot["as_of"]
    assert body["snapshot_hash"] == supply_snapshot["snapshot_hash"]
    assert body["snapshot_version"] == supply_snapshot["snapshot_version"]
    summary = body["summary"]
    assert summary["orders_count"] == expected["orders_count"]
    assert summary["units_sold"] == expected["units_sold"]
    assert summary["returned_units"] == expected["returned_units"]
    assert summary["net_goods_revenue_cents"] == expected["net_goods_revenue_cents"]
    assert summary["estimated_goods_cost_cents"] == expected["estimated_goods_cost_cents"]
    assert summary["estimated_gross_margin_cents"] == expected["estimated_gross_margin_cents"]
    assert summary["return_rate_bps"] is not None
    assert summary["estimated_gross_margin_rate_bps"] is not None
    assert body["assumptions"] and body["citations"]
    assert any(c.startswith(f"snapshot:{supply_snapshot['snapshot_version']}:supply") for c in body["citations"])
    assert resp.headers.get("X-Trace-Id")


def test_operations_overview_window_days_and_warehouse_scope(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    day7 = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01&window_days=7", headers=H_2001)
    assert day7.status_code == 200, day7.text
    body7 = day7.json()
    assert body7["window_days"] == 7
    expected7 = _expected_for_warehouse(m4_env["supply_db"], m4_env["trade_db"], "WH-US-01", 7)
    assert body7["data_freshness"]["sales_window_start"] == expected7["window_start"]
    assert body7["data_freshness"]["sales_as_of"] == expected7["sales_as_of"]
    assert body7["summary"]["net_goods_revenue_cents"] == expected7["net_goods_revenue_cents"]

    day90 = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01&window_days=90", headers=H_2001)
    assert day90.status_code == 200, day90.text
    assert day90.json()["data_freshness"]["sales_as_of"] == body7["data_freshness"]["sales_as_of"]

    # A-01 has both warehouses in scope; H_2001 only has WH-US-01.
    de = client.get("/api/v1/operations/overview?warehouse_id=WH-DE-01", headers=H_A01)
    assert de.status_code == 200, de.text
    de_body = de.json()
    expected_de = _expected_for_warehouse(m4_env["supply_db"], m4_env["trade_db"], "WH-DE-01", 30)
    assert len(de_body["products"]) == expected_de["sku_count"] == 8
    assert all(p["warehouse_id"] == "WH-DE-01" for p in de_body["products"])
    assert de_body["summary"]["net_goods_revenue_cents"] == expected_de["net_goods_revenue_cents"]

    forbidden = client.get("/api/v1/operations/overview?warehouse_id=WH-DE-01", headers=H_2001)
    assert forbidden.status_code == 403 and forbidden.json()["error_code"] == "FORBIDDEN"
    cross_tenant = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01", headers=H_3004)
    assert cross_tenant.status_code == 403 and cross_tenant.json()["error_code"] == "FORBIDDEN"
    unauthenticated = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01")
    assert unauthenticated.status_code == 401


def test_operations_overview_rejects_invalid_query_parameters(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    assert client.get("/api/v1/operations/overview", headers=H_2001).status_code == 400
    for bad in ("6", "91", "abc", "0", "-1"):
        resp = client.get(f"/api/v1/operations/overview?warehouse_id=WH-US-01&window_days={bad}", headers=H_2001)
        assert resp.status_code == 400, (bad, resp.text)
        assert resp.json()["error_code"] == "INVALID_ARGUMENT"
    forged = client.get(
        "/api/v1/operations/overview?warehouse_id=WH-US-01&tenant_id=TNT-000002", headers=H_2001,
    )
    assert forged.status_code == 403


def test_operations_overview_has_no_write_side_effects(topology, m4_env):
    before = {
        db: _table_counts(db)
        for db in (m4_env["supply_db"], m4_env["trade_db"], m4_env["control_db"])
    }
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/overview?warehouse_id=WH-US-01&window_days=30", headers=H_2001)
    assert resp.status_code == 200, resp.text
    # Error paths must also stay read-only.
    assert client.get("/api/v1/operations/overview?warehouse_id=WH-DE-01", headers=H_2001).status_code == 403
    assert client.get("/api/v1/operations/overview?warehouse_id=WH-US-01&window_days=6", headers=H_2001).status_code == 400
    after = {
        db: _table_counts(db)
        for db in (m4_env["supply_db"], m4_env["trade_db"], m4_env["control_db"])
    }
    assert after == before
