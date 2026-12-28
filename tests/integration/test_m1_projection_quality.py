# -*- coding: utf-8 -*-
"""M1: entity mappings, standard projections, quality isolation (asa_intel_test)."""
from __future__ import annotations

import json

import pytest

from app.connectors.ports import ConnectorRecord, PullPage
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.service import IngestionService
from app.projections.service import ProjectionService
from app.quality.service import QualityService
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"


class FakeAdapter:
    def __init__(self, kind: str, records: list[ConnectorRecord], domain: str = "inventory"):
        self.kind = kind
        self.records = records
        self.domain = domain

    def test_connection(self, tenant_id, env_id):
        return {"ok": True}

    def capabilities(self):
        return {"implemented": True, "read_domains": [self.domain]}

    def pull_incremental(self, tenant_id, env_id, data_domain, *, cursor=None, limit=100):
        return PullPage(domain=self.domain, records=tuple(self.records[:limit]), next_cursor="fake-1", has_more=False)

    def webhook_verify(self, *a, **k):
        raise NotImplementedError

    def read_domain(self, *a, **k):
        return []

    def write_action(self, *a, **k):
        raise NotImplementedError

    def query_receipt(self, *a, **k):
        raise NotImplementedError


def _record(external_id="WMS-X1", payload=None, source_updated_at="2026-12-28T10:00:00+08:00", as_of="2026-12-28T12:00:00+08:00", entity_type="inventory"):
    if payload is None:
        payload = {"warehouse_id": "WH-US-01", "on_hand_qty": 12, "in_transit_qty": 0, "reserved_qty": 0}
    return ConnectorRecord(entity_type, external_id, payload, source_updated_at, as_of, "1")


def _setup_wms(m1_db, connector_id="CON-WMS-01", tenant=T1, env=E1, records=None):
    svc = ConnectorService(m1_db)
    svc.register(connector_id, tenant, env, "WMS", "WMS 测试", "http://127.0.0.1:8050")
    svc.set_authority(tenant, env, "inventory", connector_id)
    ingestion = IngestionService(m1_db)
    return ingestion.pull(connector_id, FakeAdapter("WMS", records or [_record()]), "inventory", limit=50)


def test_missing_mapping_conflict_and_projection_idempotency(m1_db):
    _setup_wms(m1_db, records=[_record("WMS-X1"), _record("WMS-X2")])
    proj = ProjectionService(m1_db)
    quality = QualityService(m1_db)

    first = proj.project_pending(T1, E1)
    assert (first.processed_raw, first.projected, first.issues_created) == (2, 0, 2)
    issues = quality.list_issues(T1, E1, statuses=("OPEN",))
    assert len(issues) == 2
    assert all(i["issue_type"] == "MISSING" and i["detail_json"]["reason"] == "MAPPING_MISSING" for i in issues)
    assert quality.is_blocked(T1, E1) is True

    map_id = proj.register_mapping(T1, E1, "inventory", "SKU-1001", "WMS", "WMS-X1")
    assert proj.register_mapping(T1, E1, "inventory", "SKU-1001", "WMS", "WMS-X1") == map_id
    with pytest.raises(AppError) as conflict:
        proj.register_mapping(T1, E1, "inventory", "SKU-9999", "WMS", "WMS-X1")
    assert conflict.value.code == ErrorCode.MAPPING_CONFLICT

    # Same external id in another tenant is independent and never reused across tenants.
    other_map = proj.register_mapping(T2, E3, "inventory", "SKU-2001", "WMS", "WMS-X1")
    assert other_map != map_id
    assert proj.find_mapping(T1, E1, "inventory", "WMS", "WMS-X1")["canonical_id"] == "SKU-1001"
    assert proj.find_mapping(T2, E3, "inventory", "WMS", "WMS-X1")["canonical_id"] == "SKU-2001"

    second = proj.project_pending(T1, E1)
    assert second.projected == 1
    assert second.issues_created == 0  # existing WMS-X2 issue not duplicated

    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT projection_id, raw_id, canonical_id, mapping_version, data_json FROM standard_projections")
            rows = cur.fetchall()
            assert len(rows) == 1
            projection_id, raw_id, canonical_id, mapping_version, data_json = rows[0]
            data = json.loads(data_json) if isinstance(data_json, str) else data_json
            assert canonical_id == "SKU-1001" and mapping_version == "v1"
            assert data["source_system"] == "WMS" and data["external_id"] == "WMS-X1"
            assert data["payload"]["on_hand_qty"] == 12
    finally:
        root.close()

    assert proj.project_raw(raw_id) == projection_id
    # Resolving the old issue unblocks the scope; WMS-X2 still has no projection.
    wms_x1_issue = next(i for i in issues if i["entity_id"] == "WMS-X1")
    resolved = quality.resolve_issue(wms_x1_issue["issue_id"], T1, E1)
    assert resolved["status"] == "RESOLVED" and resolved["resolved_at"] is not None


def test_bad_and_stale_records_isolated_without_projection(m1_db):
    records = [
        _record("WMS-OK1"),
        _record("WMS-BAD-MISSING", {"warehouse_id": "WH-US-01", "in_transit_qty": 0, "reserved_qty": 0}),
        _record("WMS-BAD-CONFLICT", {"warehouse_id": "WH-US-01", "on_hand_qty": 2, "in_transit_qty": 0, "reserved_qty": 5}),
        _record("WMS-STALE", source_updated_at="2026-12-20T10:00:00+08:00"),
    ]
    _setup_wms(m1_db, records=records)
    proj = ProjectionService(m1_db)
    quality = QualityService(m1_db)

    for ext, canonical in (("WMS-OK1", "SKU-1001"), ("WMS-BAD-MISSING", "SKU-1002"), ("WMS-BAD-CONFLICT", "SKU-1003"), ("WMS-STALE", "SKU-1004")):
        proj.register_mapping(T1, E1, "inventory", canonical, "WMS", ext)

    summary = proj.project_pending(T1, E1)
    assert (summary.processed_raw, summary.projected, summary.issues_created) == (4, 1, 3)

    isolated = quality.list_issues(T1, E1, statuses=("ISOLATED",))
    assert {i["entity_id"]: i["issue_type"] for i in isolated} == {
        "WMS-BAD-MISSING": "MISSING",
        "WMS-BAD-CONFLICT": "CONFLICT",
        "WMS-STALE": "STALE",
    }
    stale = next(i for i in isolated if i["entity_id"] == "WMS-STALE")
    assert stale["detail_json"]["reason"] == "SOURCE_STALE"
    assert stale["detail_json"]["source_updated_at"].startswith("2026-12-20T10:00:00")
    assert quality.is_blocked(T1, E1) is True

    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT canonical_id FROM standard_projections")
            assert [r[0] for r in cur.fetchall()] == ["SKU-1001"]
    finally:
        root.close()

    resolved = quality.resolve_issue(isolated[0]["issue_id"])
    assert resolved["status"] == "RESOLVED"
    assert len(quality.list_issues(T1, E1, statuses=("ISOLATED",))) == 2


def test_latest_raw_version_only_is_projected(m1_db):
    svc = ConnectorService(m1_db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 测试", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    ing = IngestionService(m1_db)
    # v1 is bad (missing on_hand_qty)
    ing.pull("CON-WMS-01", FakeAdapter("WMS", [_record("WMS-V1", {"warehouse_id": "WH-US-01", "reserved_qty": 0, "in_transit_qty": 0})]), "inventory")
    # v2 corrects the payload
    ing.pull("CON-WMS-01", FakeAdapter("WMS", [_record("WMS-V1", {"warehouse_id": "WH-US-01", "on_hand_qty": 18, "reserved_qty": 0, "in_transit_qty": 0})]), "inventory")
    proj = ProjectionService(m1_db)
    proj.register_mapping(T1, E1, "inventory", "SKU-1001", "WMS", "WMS-V1")
    summary = proj.project_pending(T1, E1)
    assert (summary.processed_raw, summary.projected, summary.issues_created) == (1, 1, 0)
    assert QualityService(m1_db).list_issues(T1, E1) == []