# -*- coding: utf-8 -*-
"""M14-T2: v2 replenishment workbench service + API contract/scope tests."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app
from services.supply.service import SupplyService

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}


class _CountingSupply(SupplyService):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.connects = 0

    def _connect(self):
        self.connects += 1
        return super()._connect()


def test_workbench_uses_two_batched_queries_and_is_deterministic(m4_env):
    svc = _CountingSupply(database=m4_env["supply_db"])
    plan = svc.replenishment_workbench("WH-US-01", as_of="2026-12-28T12:00:00+08:00")
    # 1 connection for snapshot/policy + 1 connection for 3 batched queries (sales, promos, inbound batches)
    assert svc.connects == 2
    assert plan["policy_version"] == "SP-2027-02-v3"
    assert plan["snapshot_version"] == 1
    assert plan["snapshot_as_of"].startswith("2026-12-28T12:00:00")
    assert len(plan["lines"]) == 8
    assert len(plan["suggestions"]) == 6
    assert plan["plan_calc_id"].startswith("CALC-")
    assert plan["plan_calc_id"] == svc.replenishment_workbench(
        "WH-US-01", as_of="2026-12-28T12:00:00+08:00",
    )["plan_calc_id"]

    by_sku = {line["sku_id"]: line for line in plan["lines"]}
    sku1001 = by_sku["SKU-1001"]
    assert sku1001["base_daily"] == 2.0
    assert sku1001["promo_days"] == 1 and sku1001["promo_dates"] == ["2027-01-03"]
    assert sku1001["forecast_14d"] == 29
    assert sku1001["safety_stock"] == 17
    assert sku1001["target_qty"] == 46 and sku1001["gap_qty"] == 34
    assert sku1001["classification"] == "STOCKOUT_RISK"
    assert sku1001["suggested_qty"] == 40
    assert sku1001["transport"] == "air" and sku1001["arrival_date"] == "2027-01-04"
    assert sku1001["stockout_date"] == "2027-01-03"
    assert sku1001["latest_order_date"] == "2026-12-27" and sku1001["order_urgent"] is True
    assert len(sku1001["projection"]) == 37
    assert sku1001["available_now"] == 12
    assert sku1001["counted_in_transit_qty"] == 0
    assert sku1001["on_time_in_transit_qty"] == 0 and sku1001["late_in_transit_qty"] == 0
    assert sku1001["in_transit_batches"] == []
    assert sku1001["arrival_after_stockout"] is True and sku1001["pre_arrival_stockout_days"] == 1
    assert {w["code"] for w in sku1001["supply_warnings"]} == {"ARRIVAL_AFTER_STOCKOUT"}

    sku1005 = by_sku["SKU-1005"]
    assert sku1005["classification"] == "PROMO_STOCK"
    assert sku1005["forecast_14d"] == 29 and sku1005["safety_stock"] == 17
    assert sku1005["suggested_qty"] == 10
    assert sku1005["latest_order_date"] == "2027-01-08"
    assert sku1005["order_urgent"] is False
    assert by_sku["SKU-1015"]["classification"] == "SLOW_MOVING"
    assert by_sku["SKU-1015"]["suggested_qty"] == 0
    assert plan["summary"]["sku_total"] == 8
    assert plan["summary"]["suggestion_count"] == 6
    assert plan["summary"]["stockout_risk_count"] == 2
    assert plan["summary"]["promo_stock_count"] == 2
    assert plan["summary"]["urgent_order_count"] == 2
    assert plan["summary"]["earliest_stockout_date"] == "2027-01-03"
    assert plan["summary"]["promo_days_total"] == 3
    assert plan["summary"]["in_transit_warning_sku_count"] == 0
    assert plan["summary"]["arrival_after_stockout_count"] == 2
    assert plan["assumptions"] and plan["citations"]

    # Legacy v1 stays frozen for existing analysis / golden tests.
    legacy = SupplyService(database=m4_env["supply_db"]).plan_replenishment("WH-US-01")
    assert legacy["policy_version"] == "SP-2026-12-v1"
    assert legacy["total_cost_cents"] == 134000


def test_replenishment_route_contract_and_scope(topology, m4_env):
    client = TestClient(create_app(database=topology["intel"]["test_name"], control_database=m4_env["control_db"]))
    ok = client.get("/api/v1/replenishment/plan?warehouse_id=WH-US-01", headers=H_2001)
    assert ok.status_code == 200
    body = ok.json()
    assert body["policy_version"] == "SP-2027-02-v3"
    assert body["summary"]["suggestion_count"] == 6
    assert len(body["lines"]) == 8
    assert ok.headers.get("X-Trace-Id")
    assert body["error_code"] is None and body["budget_ok"] is True

    manager = client.get("/api/v1/replenishment/plan?warehouse_id=WH-DE-01", headers=H_A01)
    assert manager.status_code == 200 and manager.json()["warehouse_id"] == "WH-DE-01"

    forbidden = client.get("/api/v1/replenishment/plan?warehouse_id=WH-DE-01", headers=H_2001)
    assert forbidden.status_code == 403 and forbidden.json()["error_code"] == "FORBIDDEN"

    cross_tenant = client.get("/api/v1/replenishment/plan?warehouse_id=WH-US-01", headers=H_3004)
    assert cross_tenant.status_code == 403 and cross_tenant.json()["error_code"] == "FORBIDDEN"

    missing = client.get("/api/v1/replenishment/plan?warehouse_id=WH-US-01")
    assert missing.status_code == 401
    assert set(missing.json()) == {"error_code", "message", "trace_id"}
    assert "Traceback" not in missing.text

    not_found = client.get("/api/v1/replenishment/plan?warehouse_id=WH-XX-99", headers=H_A01)
    assert not_found.status_code == 404 and not_found.json()["error_code"] == "OBJECT_NOT_FOUND"

    bad_as_of = client.get("/api/v1/replenishment/plan?warehouse_id=WH-US-01&as_of=not-a-date", headers=H_2001)
    assert bad_as_of.status_code == 400 and bad_as_of.json()["error_code"] == "INVALID_ARGUMENT"