# -*- coding: utf-8 -*-
"""M20 integration/contract: read-only procurement fulfillment service + API."""
from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.domain.errors import AppError, ErrorCode
from app.rules.snapshot_hashes import snapshot_hash_v2
from services.supply.procurement import ProcurementFulfillmentService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}
AS_OF = "2026-12-28T12:00:00+08:00"


def _order(
    po_no: str, supplier_id: str, expected: date, created_at: datetime, lines: list[tuple[str, int, int]],
    *, warehouse_id: str = "WH-US-01",
) -> dict:
    return {
        "po_no": po_no,
        "supplier_id": supplier_id,
        "warehouse_id": warehouse_id,
        "expected_arrival_date": expected,
        "created_at": created_at,
        "lines": lines,
    }


def _receipt(
    receipt_id: str, sku_id: str, po_ref: str | None, expected: int, received: int, qualified: int,
    status: str, updated_at: datetime | None,
) -> dict:
    return {
        "receipt_id": receipt_id,
        "sku_id": sku_id,
        "warehouse_id": "WH-US-01",
        "purchase_order_ref": po_ref,
        "expected_qty": expected,
        "received_qty": received,
        "qualified_qty": qualified,
        "inspection_status": status,
        "source_ref": f"WMS-{receipt_id}",
        "source_updated_at": updated_at,
    }


def _seed_procurement(env, *, scored_supplier: bool = False) -> None:
    db = env["supply_db"]
    orders = [
        _order("PO-2026-1201", "SUP-01", date(2026, 12, 26), datetime(2026, 12, 15, 10, 0), [("SKU-1001", 10, 600)]),
        _order("PO-2026-1202", "SUP-01", date(2026, 12, 27), datetime(2026, 12, 16, 10, 0), [("SKU-1002", 20, 700)]),
        _order("PO-2026-1203", "SUP-02", date(2026, 12, 20), datetime(2026, 12, 10, 10, 0), [("SKU-1003", 10, 800)]),
        _order("PO-2026-1204", "SUP-02", date(2026, 12, 30), datetime(2026, 12, 18, 10, 0), [("SKU-1005", 10, 900)]),
        _order(
            "PO-2026-DE01", "SUP-02", date(2026, 12, 29), datetime(2026, 12, 19, 10, 0),
            [("SKU-1004", 10, 900)], warehouse_id="WH-DE-01",
        ),
    ]
    if scored_supplier:
        orders += [
            _order("PO-2026-1301", "SUP-03", date(2026, 12, 24), datetime(2026, 12, 10, 10, 0), [("SKU-1007", 5, 500)]),
            _order("PO-2026-1302", "SUP-03", date(2026, 12, 25), datetime(2026, 12, 11, 10, 0), [("SKU-1007", 5, 500)]),
            _order("PO-2026-1303", "SUP-03", date(2026, 12, 26), datetime(2026, 12, 12, 10, 0), [("SKU-1007", 5, 500)]),
        ]
    receipts = [
        _receipt("R-1201", "SKU-1001", "PO-2026-1201", 10, 10, 10, "PASSED", datetime(2026, 12, 26, 9, 0)),
        _receipt("R-1202", "SKU-1002", "PO-2026-1202", 20, 8, 8, "PARTIAL", datetime(2026, 12, 26, 10, 0)),
        _receipt("R-1204", "SKU-1005", "PO-2026-1204", 10, 10, 8, "PASSED", datetime(2026, 12, 27, 11, 0)),
        _receipt("R-UNLINKED", "SKU-1007", "PO-NOT-EXIST", 5, 5, 5, "PASSED", datetime(2026, 12, 27, 12, 0)),
    ]
    if scored_supplier:
        receipts += [
            _receipt("R-1301", "SKU-1007", "PO-2026-1301", 5, 5, 5, "PASSED", datetime(2026, 12, 24, 9, 0)),
            _receipt("R-1302", "SKU-1007", "PO-2026-1302", 5, 5, 5, "PASSED", datetime(2026, 12, 25, 9, 0)),
            _receipt("R-1303", "SKU-1007", "PO-2026-1303", 5, 5, 5, "PASSED", datetime(2026, 12, 26, 9, 0)),
        ]
    batches = [{
        "batch_id": "B-1001-ETA", "sku_id": "SKU-1001", "warehouse_id": "WH-US-01", "qty": 6,
        "eta_date": date(2027, 1, 5), "transport_mode": "sea", "source_ref": "ASN-TEST-1001",
        "status": "IN_TRANSIT",
    }]

    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT sku_id, on_hand_qty, in_transit_qty, reserved_qty, frozen_qty, unusable_qty "
                "FROM inventory_items WHERE snapshot_version=1 ORDER BY sku_id"
            )
            items = [
                {
                    "sku_id": r[0], "on_hand_qty": int(r[1]), "in_transit_qty": int(r[2]),
                    "reserved_qty": int(r[3]), "frozen_qty": int(r[4]), "unusable_qty": int(r[5]),
                }
                for r in cur.fetchall()
            ]
            for idx, order in enumerate(orders, start=1):
                total = sum(qty * cost for _sku, qty, cost in order["lines"])
                cur.execute(
                    "INSERT INTO purchase_orders (po_no, idempotency_key, change_id, supplier_id, warehouse_id, "
                    "currency, total_amount_cents, status, expected_arrival_date, request_hash, operator, via, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,'USD',%s,'DRAFT',%s,%s,'U-2001','replenish_agent',%s)",
                    (
                        order["po_no"], f"TEST-M20-{idx:02d}", f"TEST-M20-{idx:02d}", order["supplier_id"],
                        order["warehouse_id"], total, order["expected_arrival_date"], "a" * 64, order["created_at"],
                    ),
                )
                po_id = int(cur.lastrowid)
                for line_no, (sku, qty, cost) in enumerate(order["lines"], start=1):
                    cur.execute(
                        "INSERT INTO purchase_order_lines (purchase_order_id, line_no, sku_id, qty, "
                        "unit_cost_cents, line_amount_cents) VALUES (%s,%s,%s,%s,%s,%s)",
                        (po_id, line_no, sku, qty, cost, qty * cost),
                    )
            snapshot_hash = snapshot_hash_v2(
                2, "2026-12-28T12:00:00.000", items, batches, receipts,
            )
            cur.execute(
                "INSERT INTO inventory_snapshots (snapshot_version, as_of, snapshot_hash, snapshot_schema, "
                "source_system, source_ref, created_at) VALUES (2, %s, %s, 2, 'wms_sandbox', 'test:m20', NOW(3))",
                ("2026-12-28 12:00:00.000", snapshot_hash),
            )
            cur.executemany(
                "INSERT INTO inventory_items (snapshot_version, sku_id, on_hand_qty, in_transit_qty, "
                "reserved_qty, frozen_qty, unusable_qty) VALUES (2,%s,%s,%s,%s,%s,%s)",
                [
                    (
                        i["sku_id"], i["on_hand_qty"], i["in_transit_qty"], i["reserved_qty"],
                        i["frozen_qty"], i["unusable_qty"],
                    )
                    for i in items
                ],
            )
            cur.executemany(
                "INSERT INTO inventory_inbound_batches (snapshot_version, batch_id, sku_id, warehouse_id, qty, "
                "eta_date, transport_mode, source_ref, status) VALUES (2,%s,%s,%s,%s,%s,%s,%s,%s)",
                [
                    (
                        b["batch_id"], b["sku_id"], b["warehouse_id"], b["qty"], b["eta_date"],
                        b["transport_mode"], b["source_ref"], b["status"],
                    )
                    for b in batches
                ],
            )
            cur.executemany(
                "INSERT INTO inventory_receipt_facts (snapshot_version, receipt_id, sku_id, warehouse_id, "
                "purchase_order_ref, expected_qty, received_qty, qualified_qty, inspection_status, source_ref, "
                "source_updated_at) VALUES (2,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [
                    (
                        r["receipt_id"], r["sku_id"], r["warehouse_id"], r["purchase_order_ref"],
                        r["expected_qty"], r["received_qty"], r["qualified_qty"], r["inspection_status"],
                        r["source_ref"], r["source_updated_at"],
                    )
                    for r in receipts
                ],
            )
    finally:
        conn.close()


def test_overview_builds_statuses_exceptions_supplier_samples_and_unlinked_receipts(m4_env):
    _seed_procurement(m4_env)
    svc = ProcurementFulfillmentService(database=m4_env["supply_db"])
    data = svc.overview("WH-US-01", as_of=AS_OF)

    assert data["snapshot_version"] == 2 and data["snapshot_schema"] == 2
    assert data["as_of"] == "2026-12-28" and data["warehouse_name"] == "美国合成仓"
    summary = data["summary"]
    assert summary["po_total"] == 4
    assert summary["ordered_count"] == 1
    assert summary["partial_received_count"] == 1
    assert summary["received_count"] == 2
    assert summary["open_order_count"] == 2
    assert summary["overdue_po_count"] == 2
    assert summary["qc_exception_po_count"] == 2
    assert summary["qty_discrepancy_po_count"] == 1
    assert summary["unlinked_receipt_count"] == 1
    assert summary["in_transit_batch_count"] == 1 and summary["in_transit_qty_total"] == 6
    assert summary["supplier_count"] == 2
    assert summary["insufficient_supplier_count"] == 2
    assert summary["scored_supplier_count"] == 0
    assert summary["completed_po_count"] == 2
    assert summary["on_time_rate_bps"] is None

    by_po = {o["po_no"]: o for o in data["orders"]}
    assert by_po["PO-2026-1201"]["arrival_status"] == "RECEIVED"
    assert by_po["PO-2026-1202"]["arrival_status"] == "PARTIAL_RECEIVED"
    assert by_po["PO-2026-1202"]["is_overdue"] is True and by_po["PO-2026-1202"]["overdue_days"] == 1
    assert by_po["PO-2026-1202"]["qc_exception"] is True
    assert by_po["PO-2026-1202"]["has_qty_discrepancy"] is True
    assert by_po["PO-2026-1203"]["arrival_status"] == "ORDERED"
    assert by_po["PO-2026-1203"]["overdue_days"] == 8
    assert by_po["PO-2026-1204"]["qc_exception"] is True
    assert by_po["PO-2026-1204"]["has_qty_discrepancy"] is False

    cards = {c["supplier_id"]: c for c in data["suppliers"]}
    assert cards["SUP-01"]["status"] == "INSUFFICIENT_SAMPLE"
    assert cards["SUP-01"]["sample_size"] == 1 and cards["SUP-01"]["score"] is None
    assert cards["SUP-01"]["open_po_count"] == 1 and cards["SUP-01"]["overdue_po_count"] == 1
    assert cards["SUP-02"]["status"] == "INSUFFICIENT_SAMPLE"
    assert cards["SUP-02"]["qc_exception_po_count"] == 1

    assert len(data["unlinked_receipts"]) == 1
    unlinked = data["unlinked_receipts"][0]
    assert unlinked["receipt_id"] == "R-UNLINKED"
    assert unlinked["unlinked_reason"] == "PO_NOT_FOUND_IN_WAREHOUSE"
    assert data["assumptions"] and data["citations"]
    assert "snapshot:2:inventory_receipt_facts" in data["citations"]

    detail = svc.order_detail("PO-2026-1202", warehouse_id="WH-US-01", as_of=AS_OF)
    order = detail["order"]
    assert order["po_no"] == "PO-2026-1202"
    assert order["supplier_name"] == "合成供应商一"
    assert order["line_fulfillment"][0]["received_qty"] == 8
    assert order["line_fulfillment"][0]["remaining_qty"] == 12
    assert order["line_fulfillment"][0]["arrival_status"] == "PARTIAL_RECEIVED"
    assert order["receipt_facts"][0]["receipt_id"] == "R-1202"
    assert order["receipt_facts"][0]["qc_exception"] is True
    assert detail["supplier"]["supplier_id"] == "SUP-01"
    kinds = [e["kind"] for e in order["timeline"]]
    assert kinds.count("ORDER_CREATED") == 1
    assert kinds.count("EXPECTED_ARRIVAL") == 1
    assert kinds.count("RECEIPT") == 1

    detail_1001 = svc.order_detail("PO-2026-1201", as_of=AS_OF)
    batches = detail_1001["order"]["in_transit_batches"]
    assert len(batches) == 1 and batches[0]["batch_id"] == "B-1001-ETA"
    assert batches[0]["link_basis"] == "SKU"


def test_scored_supplier_uses_three_completed_orders_and_missing_timestamps_excluded(m4_env):
    _seed_procurement(m4_env, scored_supplier=True)
    svc = ProcurementFulfillmentService(database=m4_env["supply_db"])
    data = svc.overview("WH-US-01", as_of=AS_OF)
    cards = {c["supplier_id"]: c for c in data["suppliers"]}
    card = cards["SUP-03"]
    assert card["status"] == "SCORED"
    assert card["sample_size"] == 3
    assert card["on_time_po_count"] == 3
    assert card["late_po_count"] == 0
    assert card["on_time_rate_bps"] == 10000
    assert card["score"] == 100.0
    assert data["summary"]["scored_supplier_count"] == 1
    assert data["summary"]["on_time_rate_bps"] == 10000


def test_snapshot_hash_tampering_is_rejected_for_procurement_read_model(m4_env):
    _seed_procurement(m4_env)
    conn = connect_root(m4_env["supply_db"])
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE inventory_receipt_facts SET qualified_qty=9 "
                "WHERE snapshot_version=2 AND receipt_id='R-1204'"
            )
    finally:
        conn.close()
    svc = ProcurementFulfillmentService(database=m4_env["supply_db"])
    with pytest.raises(AppError) as exc:
        svc.overview("WH-US-01", as_of=AS_OF)
    assert exc.value.code == ErrorCode.SNAPSHOT_CONFLICT


def test_procurement_api_contract_scope_and_no_write_side_effects(topology, m4_env):
    _seed_procurement(m4_env)

    def _counts():
        conn = connect_root(m4_env["supply_db"])
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT (SELECT COUNT(*) FROM purchase_orders), (SELECT COUNT(*) FROM purchase_order_lines), "
                    "(SELECT COUNT(*) FROM inventory_receipt_facts), (SELECT COUNT(*) FROM audit_log)"
                )
                return tuple(int(v) for v in cur.fetchone())
        finally:
            conn.close()

    before = _counts()
    client = TestClient(create_app(database=topology["intel"]["test_name"], control_database=m4_env["control_db"]))

    ok = client.get("/api/v1/procurement/overview?warehouse_id=WH-US-01", headers=H_2001)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["warehouse_id"] == "WH-US-01"
    assert body["summary"]["po_total"] == 4
    assert len(body["orders"]) == 4 and len(body["suppliers"]) == 2
    assert ok.headers.get("X-Trace-Id")

    detail = client.get("/api/v1/procurement/orders/PO-2026-1202", headers=H_2001)
    assert detail.status_code == 200, detail.text
    assert detail.json()["order"]["po_no"] == "PO-2026-1202"

    manager = client.get("/api/v1/procurement/overview?warehouse_id=WH-DE-01", headers=H_A01)
    assert manager.status_code == 200 and manager.json()["summary"]["po_total"] == 1
    assert manager.json()["orders"][0]["po_no"] == "PO-2026-DE01"

    forbidden = client.get("/api/v1/procurement/overview?warehouse_id=WH-DE-01", headers=H_2001)
    assert forbidden.status_code == 403 and forbidden.json()["error_code"] == "FORBIDDEN"
    forbidden_detail = client.get("/api/v1/procurement/orders/PO-2026-DE01", headers=H_2001)
    assert forbidden_detail.status_code == 403 and forbidden_detail.json()["error_code"] == "FORBIDDEN"
    wrong_wh_detail = client.get(
        "/api/v1/procurement/orders/PO-2026-1202?warehouse_id=WH-DE-01", headers=H_A01
    )
    assert wrong_wh_detail.status_code == 404 and wrong_wh_detail.json()["error_code"] == "OBJECT_NOT_FOUND"

    cross_tenant = client.get("/api/v1/procurement/overview?warehouse_id=WH-US-01", headers=H_3004)
    assert cross_tenant.status_code == 403 and cross_tenant.json()["error_code"] == "FORBIDDEN"

    missing = client.get("/api/v1/procurement/overview?warehouse_id=WH-US-01")
    assert missing.status_code == 401
    assert set(missing.json()) == {"error_code", "message", "trace_id"}

    not_found_wh = client.get("/api/v1/procurement/overview?warehouse_id=WH-XX-99", headers=H_A01)
    assert not_found_wh.status_code == 404 and not_found_wh.json()["error_code"] == "OBJECT_NOT_FOUND"
    not_found_po = client.get("/api/v1/procurement/orders/PO-NOPE", headers=H_2001)
    assert not_found_po.status_code == 404 and not_found_po.json()["error_code"] == "OBJECT_NOT_FOUND"
    bad_as_of = client.get(
        "/api/v1/procurement/overview?warehouse_id=WH-US-01&as_of=not-a-date", headers=H_2001
    )
    assert bad_as_of.status_code == 400 and bad_as_of.json()["error_code"] == "INVALID_ARGUMENT"

    assert _counts() == before
