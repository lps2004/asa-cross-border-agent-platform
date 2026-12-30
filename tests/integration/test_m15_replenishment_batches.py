# -*- coding: utf-8 -*-
"""M15-T2: v3 workbench service loads snapshot-scoped inbound batches and reconciles them."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.fixtures import synthetic as F
from scripts import seed_supply
from services.supply.service import SupplyService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
AS_OF = "2026-12-28T12:00:00+08:00"


def _seed_snapshot2_with_batches(supply_db: str) -> None:
    overrides = {"SKU-1001": 40, "SKU-1005": 10, "SKU-1003": 20, "SKU-1007": 5}
    items = [
        (sku, F.SKU_INVENTORY[sku][0], overrides.get(sku, F.SKU_INVENTORY[sku][1]), F.SKU_INVENTORY[sku][2])
        for sku in F.SKU_IDS
    ]
    snapshot_hash = seed_supply.compute_snapshot_hash(2, seed_supply.AS_OF_TEXT, items)
    conn = connect_root(supply_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO inventory_snapshots (snapshot_version, as_of, snapshot_hash, created_at) "
                "VALUES (%s, %s, %s, %s)",
                (2, seed_supply.AS_OF_DB, snapshot_hash, seed_supply.FIXED_AT),
            )
            cur.executemany(
                "INSERT INTO inventory_items (snapshot_version, sku_id, on_hand_qty, in_transit_qty, reserved_qty) "
                "VALUES (%s, %s, %s, %s, %s)",
                [(2, sku, on, transit, reserved) for sku, on, transit, reserved in items],
            )
            cur.executemany(
                "INSERT INTO inventory_inbound_batches "
                "(snapshot_version, batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'IN_TRANSIT')",
                [
                    (2, "B-1001-LATE", "SKU-1001", "WH-US-01", 40, "2027-01-20", "sea", "ASN-DEMO-1001"),
                    (2, "B-1005-ON", "SKU-1005", "WH-US-01", 10, "2027-01-02", "air", "ASN-DEMO-1005"),
                    (2, "B-1003-OLD", "SKU-1003", "WH-US-01", 20, "2026-12-25", "sea", "ASN-DEMO-1003"),
                ],
            )
    finally:
        conn.close()


class _CountingSupply(SupplyService):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.connects = 0

    def _connect(self):
        self.connects += 1
        return super()._connect()


def test_workbench_v3_reads_snapshot_batches_with_two_connections(m4_env):
    supply_db = m4_env["supply_db"]
    _seed_snapshot2_with_batches(supply_db)
    svc = _CountingSupply(database=supply_db)
    plan = svc.replenishment_workbench("WH-US-01", as_of=AS_OF)
    assert svc.connects == 2  # snapshot/policy connection + 1 batched connection (sales/promos/batches)
    assert plan["policy_version"] == "SP-2027-03-v4"
    assert plan["snapshot_version"] == 2
    by_sku = {line["sku_id"]: line for line in plan["lines"]}

    # SKU-1001: 40 units arrive Jan 20, after the Jan 3 stockout -> late warning,
    # order still 40 (the v2 bug would have seen 52 supply and suggested 0).
    s1001 = by_sku["SKU-1001"]
    assert s1001["available_now"] == 12
    assert s1001["effective_supply"] == 12
    assert s1001["late_in_transit_qty"] == 40 and s1001["counted_in_transit_qty"] == 0
    assert s1001["stockout_date"] == "2027-01-03"
    assert s1001["suggested_qty"] == 40
    assert s1001["in_transit_batches"] == [{
        "batch_id": "B-1001-LATE", "qty": 40, "eta_date": "2027-01-20",
        "transport_mode": "sea", "source_ref": "ASN-DEMO-1001",
        "status": "LATE", "late_days": 17,
    }]
    assert "LATE_IN_TRANSIT" in {w["code"] for w in s1001["supply_warnings"]}

    # SKU-1005: 10 units arrive Jan 2 before stockout -> counted, no order needed.
    s1005 = by_sku["SKU-1005"]
    assert s1005["classification"] == "HEALTHY"
    assert s1005["suggested_qty"] == 0
    assert s1005["on_time_in_transit_qty"] == 10 and s1005["counted_in_transit_qty"] == 10
    assert s1005["in_transit_batches"][0]["status"] == "ON_TIME"

    # SKU-1003: overdue batch (ETA before as_of) is excluded and warned.
    s1003 = by_sku["SKU-1003"]
    assert s1003["overdue_in_transit_qty"] == 20
    assert s1003["counted_in_transit_qty"] == 0
    assert s1003["in_transit_batches"][0]["status"] == "OVERDUE"
    assert "OVERDUE_IN_TRANSIT" in {w["code"] for w in s1003["supply_warnings"]}

    # SKU-1007: in_transit_qty=5 without batch rows -> unbatched residual excluded.
    s1007 = by_sku["SKU-1007"]
    assert s1007["unallocated_in_transit_qty"] == 5
    assert s1007["counted_in_transit_qty"] == 0
    assert s1007["suggested_qty"] == 10
    assert "UNBATCHED_IN_TRANSIT" in {w["code"] for w in s1007["supply_warnings"]}

    summary = plan["summary"]
    assert summary["sku_total"] == 8
    assert summary["suggestion_count"] == 5
    assert summary["late_in_transit_sku_count"] == 1
    assert summary["late_in_transit_qty_total"] == 40
    assert summary["on_time_in_transit_qty_total"] == 10
    assert summary["overdue_in_transit_sku_count"] == 1
    assert summary["unallocated_in_transit_sku_count"] == 1
    assert summary["in_transit_warning_sku_count"] == 3
    assert f"inventory_inbound_batches:2:SKU-1001:B-1001-LATE" in plan["citations"]
    assert "snapshot:2:inventory_inbound_batches" in plan["citations"]


def test_v3_route_returns_batch_fields_and_warnings(topology, m4_env):
    _seed_snapshot2_with_batches(m4_env["supply_db"])
    client = TestClient(create_app(database=topology["intel"]["test_name"], control_database=m4_env["control_db"]))
    resp = client.get("/api/v1/replenishment/plan?warehouse_id=WH-US-01", headers=H_2001)
    assert resp.status_code == 200
    body = resp.json()
    assert body["policy_version"] == "SP-2027-03-v4"
    assert body["snapshot_version"] == 2
    line = next(x for x in body["lines"] if x["sku_id"] == "SKU-1001")
    assert line["late_in_transit_qty"] == 40
    assert line["in_transit_batches"][0]["batch_id"] == "B-1001-LATE"
    assert any(w["code"] == "LATE_IN_TRANSIT" for w in line["supply_warnings"])
    assert body["summary"]["late_in_transit_sku_count"] == 1