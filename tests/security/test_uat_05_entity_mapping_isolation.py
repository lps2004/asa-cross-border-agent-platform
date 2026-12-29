# -*- coding: utf-8 -*-
"""UAT-05: explicit entity mappings, conflict rejection, versioning and tenant isolation."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.import_service import ImportService
from app.projections.service import ProjectionService
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"
AS_OF = "2026-12-28T12:00:00+08:00"
SRC_TS = "2026-12-28T10:00:00+08:00"


def _setup_connectors(db):
    svc = ConnectorService(db)
    for cid, tenant, env, kind, domain in (
        ("CON-ERP-01", T1, E1, "ERP", "catalog"),
        ("CON-CHN-01", T1, E1, "CHANNEL", "shops"),
        ("CON-WMS-01", T1, E1, "WMS", "warehouses"),
        ("CON-OMS-01", T1, E1, "OMS", "orders"),
        ("CON-CRM-01", T1, E1, "CRM", "customers"),
        ("CON-ERP-T2", T2, E3, "ERP", "catalog"),
    ):
        svc.register(cid, tenant, env, kind, f"{kind} 沙箱", "http://127.0.0.1:8050")
        svc.set_authority(tenant, env, domain, cid)


def _import(db, connector, domain, entity_type, external_id, payload, tag="a"):
    body = json.dumps({
        "entity_type": entity_type, "external_id": external_id, "payload": payload,
        "source_updated_at": SRC_TS, "as_of": AS_OF,
    }, ensure_ascii=False).encode("utf-8")
    job = ImportService(db).import_file(connector, domain, f"{tag}.jsonl", body + b"\n")
    assert job["status"] == "COMPLETED", job
    return job


def test_five_entity_types_explicit_mapping_and_no_similarity_merge(m5_db):
    _setup_connectors(m5_db)
    proj = ProjectionService(m5_db)
    proj.register_mapping(T1, E1, "product", "C-PROD-1", "ERP", "ERP-SKU-1")
    proj.register_mapping(T1, E1, "shop", "C-SHOP-1", "CHANNEL", "CHN-SHOP-1")
    proj.register_mapping(T1, E1, "warehouse", "C-WH-1", "WMS", "WMS-WH-1")
    proj.register_mapping(T1, E1, "order", "C-ORD-1", "OMS", "OMS-ORD-1")
    proj.register_mapping(T1, E1, "customer", "C-CUST-1", "CRM", "CRM-CUST-1")

    _import(m5_db, "CON-ERP-01", "catalog", "product", "ERP-SKU-1", {
        "title": "杯子", "category": "HOME", "warehouse_id": "WH-1",
        "supplier_id": "SUP-1", "unit_cost_cents": 100,
    }, "p1")
    _import(m5_db, "CON-CHN-01", "shops", "shop", "CHN-SHOP-1", {
        "shop_id": "SHOP-US-01", "shop_name": "同名店铺", "channel": "MARKETPLACE", "active": True,
    }, "s1")
    # Similar shop name with a different external id must NOT auto-merge.
    _import(m5_db, "CON-CHN-01", "shops", "shop", "CHN-SHOP-2", {
        "shop_id": "SHOP-DE-01", "shop_name": "同名店铺", "channel": "MARKETPLACE", "active": True,
    }, "s2")
    _import(m5_db, "CON-WMS-01", "warehouses", "warehouse", "WMS-WH-1", {
        "warehouse_id": "WH-1", "name": "仓一", "active": True, "capacity_units": 100,
    }, "w1")
    _import(m5_db, "CON-OMS-01", "orders", "order", "OMS-ORD-1", {
        "customer_id": "CUST-1", "status": "PAID", "goods_cents": 100, "discount_cents": 0,
        "freight_cents": 0, "paid_cents": 100,
        "items": [{"sku_id": "SKU-1", "qty": 1, "unit_price_cents": 100}],
    }, "o1")
    _import(m5_db, "CON-CRM-01", "customers", "customer", "CRM-CUST-1", {
        "display_name": "买家一", "tier": "STANDARD",
    }, "c1")

    summary = proj.project_pending(T1, E1, mapping_version="v1")
    assert summary.processed_raw == 6 and summary.projected == 5 and summary.issues_created == 1
    mappings = proj.list_mappings(T1, E1)
    assert {m["entity_type"] for m in mappings} == {"product", "shop", "warehouse", "order", "customer"}
    assert proj.list_mappings(T1, E1, entity_type="shop", canonical_id="C-SHOP-1")[0]["external_id"] == "CHN-SHOP-1"

    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT entity_type, canonical_id FROM standard_projections WHERE tenant_id=%s AND env_id=%s", (T1, E1))
            rows = cur.fetchall()
            cur.execute("SELECT issue_type, status, entity_id FROM quality_issues WHERE tenant_id=%s AND env_id=%s", (T1, E1))
            issues = cur.fetchall()
    finally:
        root.close()
    assert {r[0] for r in rows} == {"product", "shop", "warehouse", "order", "customer"} and len(rows) == 5
    assert issues == (("MISSING", "OPEN", "CHN-SHOP-2"),)


def test_mapping_conflict_rejection_without_silent_merge(m5_db):
    _setup_connectors(m5_db)
    proj = ProjectionService(m5_db)
    proj.register_mapping(T1, E1, "shop", "C-SHOP-1", "CHANNEL", "CHN-SHOP-1")
    with pytest.raises(AppError) as exc:
        proj.register_mapping(T1, E1, "shop", "C-SHOP-OTHER", "CHANNEL", "CHN-SHOP-1")
    assert exc.value.code == ErrorCode.MAPPING_CONFLICT
    with pytest.raises(AppError) as upd_exc:
        proj.update_mapping(T1, E1, "shop", "CHANNEL", "CHN-SHOP-1", "C-SHOP-OTHER", "v1")
    assert upd_exc.value.code == ErrorCode.MAPPING_CONFLICT
    with pytest.raises(AppError) as empty:
        proj.update_mapping(T1, E1, "shop", "CHANNEL", "CHN-SHOP-1", " ", "v2")
    assert empty.value.code == ErrorCode.INVALID_ARGUMENT


def test_cross_tenant_isolated_and_mapping_update_creates_new_version(m5_db):
    _setup_connectors(m5_db)
    proj = ProjectionService(m5_db)
    map1 = proj.register_mapping(T1, E1, "product", "C-T1", "ERP", "ERP-SAME")
    proj.register_mapping(T2, E3, "product", "C-T2", "ERP", "ERP-SAME")
    assert proj.find_mapping(T1, E1, "product", "ERP", "ERP-SAME")["canonical_id"] == "C-T1"
    assert proj.find_mapping(T2, E3, "product", "ERP", "ERP-SAME")["canonical_id"] == "C-T2"
    assert proj.find_mapping(T2, E3, "product", "ERP", "ERP-SAME")["map_id"] != map1

    payload_v1 = {"title": "杯子", "category": "HOME", "warehouse_id": "WH-1", "supplier_id": "SUP-1", "unit_cost_cents": 100}
    _import(m5_db, "CON-ERP-01", "catalog", "product", "ERP-SAME", payload_v1, "t1a")
    _import(m5_db, "CON-ERP-T2", "catalog", "product", "ERP-SAME", payload_v1, "t2a")
    proj.project_pending(T1, E1, mapping_version="v1")
    proj.project_pending(T2, E3, mapping_version="v1")

    # New mapping version for tenant 1
    trace = uuid4().hex
    updated = proj.update_mapping(T1, E1, "product", "ERP", "ERP-SAME", "C-T1-V2", "v2",
                                  actor="U-1001", role_code="ADMIN", trace_id=trace)
    assert updated["mapping_version"] == "v2" and updated["idempotent"] is False
    assert proj.find_mapping(T1, E1, "product", "ERP", "ERP-SAME", "v1")["canonical_id"] == "C-T1"
    payload_v2 = {**payload_v1, "unit_cost_cents": 150}
    _import(m5_db, "CON-ERP-01", "catalog", "product", "ERP-SAME", payload_v2, "t1b")
    summary = proj.project_pending(T1, E1, mapping_version="v2")
    assert summary.projected == 1

    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT tenant_id, mapping_version, canonical_id, data_json FROM standard_projections WHERE entity_type='product' ORDER BY tenant_id, projected_at, projection_id")
            rows = cur.fetchall()
            cur.execute("SELECT action, trace_id, detail_json FROM audit_log WHERE target=%s AND trace_id=%s", (updated["map_id"], trace))
            audits = cur.fetchall()
    finally:
        root.close()
    t1_rows = [r for r in rows if r[0] == T1]
    t2_rows = [r for r in rows if r[0] == T2]
    assert [r[1:3] for r in t1_rows] == [("v1", "C-T1"), ("v2", "C-T1-V2")]
    assert len(t2_rows) == 1 and t2_rows[0][1] == "v1" and t2_rows[0][2] == "C-T2"
    old_json = json.loads(t1_rows[0][3])
    assert old_json["canonical_id"] == "C-T1" and old_json["mapping_version"] == "v1"
    assert audits and audits[0][0] == "mapping_updated" and audits[0][1] == trace
    assert json.loads(audits[0][2])["previous_versions"] == ["v1"]