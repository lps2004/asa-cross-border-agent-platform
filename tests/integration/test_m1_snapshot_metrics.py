# -*- coding: utf-8 -*-
"""M1: immutable snapshot hash recomputation, metric semantic layer, quality gate."""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.connectors.ports import ConnectorRecord, PullPage
from app.connectors.registry import ConnectorRegistry
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.service import IngestionService
from app.metrics.definitions import METRIC_VERSION
from app.metrics.service import SnapshotService
from app.projections.service import ProjectionService
from app.quality.service import QualityService
from services.sandbox.app import create_app
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"
AS_OF = "2026-12-28T12:00:00+08:00"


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


def _inv(external_id, on_hand=12, reserved=0, in_transit=0, as_of=AS_OF, source_updated_at="2026-12-28T10:00:00+08:00"):
    return ConnectorRecord(
        "inventory", external_id,
        {"warehouse_id": "WH-US-01", "on_hand_qty": on_hand, "in_transit_qty": in_transit, "reserved_qty": reserved},
        source_updated_at, as_of, "1",
    )


def _metric_map(svc: SnapshotService, snapshot_id: str):
    return {(m["metric_key"], m["dimension_key"]): m["value_decimal"] for m in svc.load_metrics(snapshot_id)}


def test_full_inventory_snapshot_metrics_hash_and_replay(m1_db):
    registry = ConnectorRegistry.build_default(base_url="", client=TestClient(create_app()))
    conn_svc = ConnectorService(m1_db)
    conn_svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    conn_svc.set_authority(T1, E1, "inventory", "CON-WMS-01")

    ing = IngestionService(m1_db)
    summary = ing.pull("CON-WMS-01", registry.get("WMS"), "inventory", limit=3)
    assert (summary.raw_inserted, summary.next_cursor) == (3, "3")

    proj = ProjectionService(m1_db)
    for idx in range(1, 4):
        proj.register_mapping(T1, E1, "inventory", f"SKU-100{idx}", "WMS", f"WMS-SKU-100{idx}")
    batch = proj.project_pending(T1, E1)
    assert (batch.processed_raw, batch.projected, batch.issues_created) == (3, 3, 0)

    snap = SnapshotService(m1_db)
    s1 = snap.build(T1, E1, AS_OF)
    assert s1["version"] == 1 and s1["status"] == "READY"
    assert s1["source_count"] == 9  # 3 raw + 3 projection + 3 rule/metric-version sources
    assert s1["metric_count"] == 7  # 3 on_hand + 3 available + 1 total
    assert len(s1["hash"]) == 64
    assert snap.get_snapshot(s1["snapshot_id"])["status"] == "READY"
    assert snap.verify_hash(s1["snapshot_id"]) is True

    values = _metric_map(snap, s1["snapshot_id"])
    assert values[("sku_on_hand_qty", "sku=SKU-1001")] == Decimal("12.000000")
    assert values[("sku_available_qty", "sku=SKU-1003")] == Decimal("12.000000")
    assert values[("inventory_available_total", "")] == Decimal("36.000000")
    assert len(snap.load_metrics(s1["snapshot_id"], "sku_on_hand_qty")) == 3

    metrics = snap.load_metrics(s1["snapshot_id"], "inventory_available_total")
    assert len(metrics) == 1
    total = metrics[0]
    assert total["metric_version"] == METRIC_VERSION and total["unit"] == "qty"
    assert total["lineage_json"]["sku_count"] == 3
    assert len(total["lineage_json"]["projection_ids"]) == 3
    assert len(total["lineage_json"]["raw_ids"]) == 3

    sources = snap.load_sources(s1["snapshot_id"])
    assert {s["source_type"] for s in sources} == {"RAW_RECORD", "PROJECTION", "METRIC"}
    assert all(len(s["hash"]) == 64 for s in sources)

    # Explicit duplicate version is rejected (service-level immutability).
    with pytest.raises(AppError) as conflict:
        snap.build(T1, E1, AS_OF, version=1)
    assert conflict.value.code == ErrorCode.SNAPSHOT_CONFLICT

    # Rebuilding same inputs as a new version yields identical source/metric evidence.
    s2 = snap.build(T1, E1, AS_OF)
    assert s2["version"] == 2 and s2["snapshot_id"] != s1["snapshot_id"]
    assert s2["hash"] != s1["hash"]  # version is part of snapshot identity/hash
    assert snap.verify_hash(s2["snapshot_id"]) is True
    assert _metric_map(snap, s2["snapshot_id"]) == values
    assert snap.load_sources(s2["snapshot_id"]) == sources

    # Delete snapshot rows only and rebuild v1 from unchanged projections -> identical hash.
    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute(f"DELETE FROM `{m1_db}`.metric_values")
            cur.execute(f"DELETE FROM `{m1_db}`.snapshot_sources")
            cur.execute(f"DELETE FROM `{m1_db}`.analysis_snapshots")
    finally:
        root.close()
    replay = snap.build(T1, E1, AS_OF, version=1)
    assert replay["hash"] == s1["hash"]
    assert snap.verify_hash(replay["snapshot_id"]) is True


def test_snapshot_quality_gate_blocks_isolated_and_missing_mapping_issues(m1_db):
    conn_svc = ConnectorService(m1_db)
    conn_svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 测试", "http://127.0.0.1:8050")
    conn_svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    ing = IngestionService(m1_db)
    ing.pull(
        "CON-WMS-01",
        FakeAdapter("WMS", [
            _inv("WMS-OK1", on_hand=12),
            _inv("WMS-BAD1", on_hand=2, reserved=5),
            _inv("WMS-NOMAP", on_hand=9),
        ]),
        "inventory",
        limit=10,
    )
    proj = ProjectionService(m1_db)
    proj.register_mapping(T1, E1, "inventory", "SKU-1001", "WMS", "WMS-OK1")
    proj.register_mapping(T1, E1, "inventory", "SKU-1002", "WMS", "WMS-BAD1")
    batch = proj.project_pending(T1, E1)
    assert (batch.processed_raw, batch.projected, batch.issues_created) == (3, 1, 2)

    quality = QualityService(m1_db)
    blocked_issues = quality.list_issues(T1, E1, statuses=("OPEN", "ISOLATED"))
    assert {i["entity_id"]: i["status"] for i in blocked_issues} == {
        "WMS-BAD1": "ISOLATED",
        "WMS-NOMAP": "OPEN",
    }

    snap = SnapshotService(m1_db)
    with pytest.raises(AppError) as blocked:
        snap.build(T1, E1, AS_OF)
    assert blocked.value.code == ErrorCode.QUALITY_BLOCKED
    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{m1_db}`.analysis_snapshots")
            assert cur.fetchone()[0] == 0
    finally:
        root.close()

    for issue in blocked_issues:
        quality.resolve_issue(issue["issue_id"], T1, E1)
    assert quality.is_blocked(T1, E1) is False

    result = snap.build(T1, E1, AS_OF)
    assert result["source_count"] == 5 and result["metric_count"] == 3
    values = _metric_map(snap, result["snapshot_id"])
    assert values[("inventory_available_total", "")] == Decimal("12.000000")
    assert snap.verify_hash(result["snapshot_id"]) is True


def test_snapshot_requires_current_authority(m1_db):
    conn_svc = ConnectorService(m1_db)
    conn_svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 测试", "http://127.0.0.1:8050")
    auth = conn_svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    ing = IngestionService(m1_db)
    ing.pull("CON-WMS-01", FakeAdapter("WMS", [_inv("WMS-OK1")]), "inventory", limit=10)
    proj = ProjectionService(m1_db)
    proj.register_mapping(T1, E1, "inventory", "SKU-1001", "WMS", "WMS-OK1")
    proj.project_pending(T1, E1)

    conn_svc.deactivate_authority(auth["authority_id"], T1, E1)
    snap = SnapshotService(m1_db)
    with pytest.raises(AppError) as err:
        snap.build(T1, E1, AS_OF)
    assert err.value.code == ErrorCode.AUTHORITY_REQUIRED


def test_cross_tenant_snapshots_never_mix_data(m1_db):
    svc = ConnectorService(m1_db)
    svc.register("CON-WMS-T1", T1, E1, "WMS", "WMS T1", "http://127.0.0.1:8050")
    svc.register("CON-WMS-T2", T2, E3, "WMS", "WMS T2", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-T1")
    svc.set_authority(T2, E3, "inventory", "CON-WMS-T2")
    ing = IngestionService(m1_db)
    ing.pull("CON-WMS-T1", FakeAdapter("WMS", [_inv("WMS-SHARED", on_hand=12)]), "inventory")
    ing.pull("CON-WMS-T2", FakeAdapter("WMS", [_inv("WMS-SHARED", on_hand=20)]), "inventory")
    proj = ProjectionService(m1_db)
    proj.register_mapping(T1, E1, "inventory", "SKU-1001", "WMS", "WMS-SHARED")
    proj.register_mapping(T2, E3, "inventory", "SKU-2001", "WMS", "WMS-SHARED")
    proj.project_pending(T1, E1)
    proj.project_pending(T2, E3)

    snap = SnapshotService(m1_db)
    s1 = snap.build(T1, E1, AS_OF)
    s2 = snap.build(T2, E3, AS_OF)
    assert _metric_map(snap, s1["snapshot_id"])[("inventory_available_total", "")] == Decimal("12.000000")
    assert _metric_map(snap, s2["snapshot_id"])[("inventory_available_total", "")] == Decimal("20.000000")
    assert snap.verify_hash(s1["snapshot_id"]) and snap.verify_hash(s2["snapshot_id"])
    # T1 canonical mapping stays SKU-1001, T2 stays SKU-2001.
    assert ("sku_available_qty", "sku=SKU-1001") in _metric_map(snap, s1["snapshot_id"])
    assert ("sku_available_qty", "sku=SKU-2001") in _metric_map(snap, s2["snapshot_id"])