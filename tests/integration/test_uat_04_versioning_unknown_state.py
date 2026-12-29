# -*- coding: utf-8 -*-
"""UAT-04: raw versioning, three time fields, unknown/missing isolation, replay repair."""
from __future__ import annotations

import json
from datetime import datetime

from app.connectors.service import ConnectorService
from app.ingestion.import_service import ImportService
from app.projections.service import ProjectionService
from app.quality.service import QualityService
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"


def _setup(db):
    svc = ConnectorService(db)
    for cid, kind, domain in (
        ("CON-WMS-01", "WMS", "inventory"),
        ("CON-OMS-01", "OMS", "orders"),
        ("CON-ERP-01", "ERP", "catalog"),
    ):
        svc.register(cid, T1, E1, kind, f"{kind} 沙箱", "http://127.0.0.1:8050")
        svc.set_authority(T1, E1, domain, cid)


def _row(entity_type, external_id, payload, source_updated_at="2026-12-27T10:00:00+08:00"):
    return json.dumps({
        "entity_type": entity_type, "external_id": external_id, "payload": payload,
        "source_updated_at": source_updated_at, "as_of": "2026-12-28T12:00:00+08:00",
    }, ensure_ascii=False).encode("utf-8") + b"\n"


def test_same_hash_no_new_version_changed_content_new_version_and_three_times(m5_db):
    _setup(m5_db)
    ing = ImportService(m5_db)
    p1 = {"warehouse_id": "WH-1", "on_hand_qty": 10, "in_transit_qty": 0, "reserved_qty": 0}
    body1 = _row("inventory", "WMS-SKU-X", p1, "2026-12-27T10:00:00+08:00")
    job1 = ing.import_file("CON-WMS-01", "inventory", "v1.jsonl", body1)
    assert job1["status"] == "COMPLETED" and job1["inserted_rows"] == 1
    job1_dup = ing.import_file("CON-WMS-01", "inventory", "v1.jsonl", body1)
    assert job1_dup.get("idempotent") is True and job1_dup["job_id"] == job1["job_id"]

    p2 = {**p1, "on_hand_qty": 12}
    body2 = _row("inventory", "WMS-SKU-X", p2, "2026-12-28T09:00:00+08:00")
    job2 = ing.import_file("CON-WMS-01", "inventory", "v2.jsonl", body2)
    assert job2["status"] == "COMPLETED" and job2["inserted_rows"] == 1

    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute(
                """SELECT version, payload_hash, source_updated_at, observed_at, as_of, payload_json
                   FROM raw_records WHERE connector_id='CON-WMS-01' AND external_id='WMS-SKU-X'
                   ORDER BY version"""
            )
            rows = cur.fetchall()
    finally:
        root.close()
    assert [r[0] for r in rows] == [1, 2]
    assert rows[0][1] != rows[1][1]
    assert [str(r[2]) for r in rows] == ["2026-12-27 10:00:00", "2026-12-28 09:00:00"]
    assert all(r[3] is not None for r in rows)
    assert all(str(r[4]) == "2026-12-28 12:00:00" for r in rows)
    assert json.loads(rows[0][5])["on_hand_qty"] == 10 and json.loads(rows[1][5])["on_hand_qty"] == 12


def test_unknown_and_missing_fields_isolated_then_replay_repairs(m5_db):
    _setup(m5_db)
    ing = ImportService(m5_db)
    proj = ProjectionService(m5_db)
    q = QualityService(m5_db)
    proj.register_mapping(T1, E1, "order", "C-ORD-1", "OMS", "OMS-ORD-1")
    proj.register_mapping(T1, E1, "product", "C-PROD-1", "ERP", "ERP-SKU-1")

    base_order = {
        "customer_id": "CUST-1", "status": "MYSTERY", "goods_cents": 100,
        "discount_cents": 0, "freight_cents": 0, "paid_cents": 100,
        "items": [{"sku_id": "SKU-1", "qty": 1, "unit_price_cents": 100}],
    }
    ing.import_file("CON-OMS-01", "orders", "o1.jsonl", _row("order", "OMS-ORD-1", base_order))
    ing.import_file("CON-ERP-01", "catalog", "p1.jsonl", _row("product", "ERP-SKU-1", {"category": "HOME"}))
    summary = proj.project_pending(T1, E1, mapping_version="v1")
    assert summary.processed_raw == 2 and summary.projected == 0 and summary.issues_created == 2
    issues = q.list_issues(T1, E1)
    assert {(i["entity_type"], i["issue_type"], i["status"]) for i in issues} == {
        ("order", "UNKNOWN", "ISOLATED"), ("product", "MISSING", "ISOLATED"),
    }
    assert all(i["entity_type"] != "order" or i["entity_id"] == "OMS-ORD-1" for i in issues)

    # Repair replay: new raw version, new projection, old issue kept as history.
    fixed_order = {**base_order, "status": "PAID"}
    ing.import_file("CON-OMS-01", "orders", "o2.jsonl", _row("order", "OMS-ORD-1", fixed_order))
    repaired = proj.project_pending(T1, E1, mapping_version="v1")
    assert repaired.projected == 1
    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT version FROM raw_records WHERE external_id='OMS-ORD-1' ORDER BY version")
            versions = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT p.canonical_id, p.mapping_version FROM standard_projections p JOIN raw_records r ON r.raw_id=p.raw_id WHERE r.external_id='OMS-ORD-1'")
            projections = cur.fetchall()
            cur.execute("SELECT issue_type, status FROM quality_issues WHERE entity_type='order' AND entity_id='OMS-ORD-1'")
            order_issues = cur.fetchall()
    finally:
        root.close()
    assert versions == [1, 2]
    assert projections == (("C-ORD-1", "v1"),)
    assert order_issues == (("UNKNOWN", "ISOLATED"),)


def test_older_fact_arriving_late_does_not_overwrite_newer_current(m5_db):
    from app.metrics.service import SnapshotService
    from app.quality.service import QualityService

    _setup(m5_db)
    ing = ImportService(m5_db)
    proj = ProjectionService(m5_db)
    proj.register_mapping(T1, E1, "inventory", "C-INV-OOO", "WMS", "WMS-OOO")
    p = {"warehouse_id": "WH-US-01", "on_hand_qty": 10, "in_transit_qty": 0, "reserved_qty": 0}
    ing.import_file("CON-WMS-01", "inventory", "a.jsonl", _row("inventory", "WMS-OOO", p, "2026-12-28T10:00:00+08:00"))
    ing.import_file(
        "CON-WMS-01", "inventory", "b.jsonl",
        _row("inventory", "WMS-OOO", {**p, "on_hand_qty": 20}, "2026-12-28T12:00:00+08:00"),
    )
    proj.project_pending(T1, E1, mapping_version="v1")
    # Version 3 arrives later in ingestion order but carries an older fact time (09:00).
    ing.import_file(
        "CON-WMS-01", "inventory", "c.jsonl",
        _row("inventory", "WMS-OOO", {**p, "on_hand_qty": 99}, "2026-12-28T09:00:00+08:00"),
    )
    proj.project_pending(T1, E1, mapping_version="v1")
    report = QualityService(m5_db).coverage_report(
        T1, E1, "inventory", as_of=datetime(2026, 12, 28, 12, 0, 0),
    )
    assert report["last_source_updated_at"].startswith("2026-12-28T12:00:00")

    snap = SnapshotService(m5_db)
    built = snap.build(T1, E1, "2026-12-28T13:00:00+08:00")
    metrics = snap.load_metrics(built["snapshot_id"])
    on_hand = next(m for m in metrics if m["metric_key"] == "sku_on_hand_qty")
    assert str(on_hand["value_decimal"]) == "20.000000"