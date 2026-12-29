# -*- coding: utf-8 -*-
"""M5 Task 7: coverage over expected canonical IDs, freshness scan, resolve audit, replay."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from uuid import uuid4

from app.connectors.service import ConnectorService
from app.ingestion.import_service import ImportService
from app.projections.service import ProjectionService
from app.quality.service import QualityService
from app.metrics.service import SnapshotService
from app.domain.errors import AppError, ErrorCode
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


def _setup(db):
    svc = ConnectorService(db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    proj = ProjectionService(db)
    proj.register_mapping(T1, E1, "inventory", "C-INV-A", "WMS", "WMS-A")
    proj.register_mapping(T1, E1, "inventory", "C-INV-B", "WMS", "WMS-B")
    return ImportService(db), proj, QualityService(db)


def _inv_row(external_id: str, source_updated_at: str, on_hand: int = 10) -> bytes:
    record = {
        "entity_type": "inventory", "external_id": external_id,
        "payload": {"warehouse_id": "WH-US-01", "on_hand_qty": on_hand,
                    "in_transit_qty": 0, "reserved_qty": 0},
        "source_updated_at": source_updated_at, "as_of": AS_OF,
    }
    return json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n"


def test_coverage_expected_ids_missing_not_zero_filled_and_stale(m5_db):
    ing, proj, q = _setup(m5_db)
    ing.import_file("CON-WMS-01", "inventory", "a.jsonl", _inv_row("WMS-A", "2026-12-28T10:00:00+08:00"))
    proj.project_pending(T1, E1, mapping_version="v1")

    ref = datetime(2026, 12, 29, 12, 0, 0)
    report = q.coverage_report(T1, E1, "inventory", as_of=ref)
    assert report["expected_count"] == 2 and report["covered_count"] == 1
    assert report["coverage_rate"] == 0.5
    assert report["missing_ids"] == ["C-INV-B"]
    assert report["stale_ids"] == [] and report["fresh"] is True
    assert report["last_source_updated_at"].startswith("2026-12-28T10:00:00")
    assert report["last_observed_at"] is not None

    explicit = q.coverage_report(T1, E1, "inventory", as_of=ref,
                                 expected_ids=["C-INV-A", "C-INV-B", "C-INV-C"])
    assert explicit["expected_count"] == 3 and explicit["covered_count"] == 1
    assert explicit["coverage_rate"] == 0.333333
    assert explicit["missing_ids"] == ["C-INV-B", "C-INV-C"]

    all_domains = q.coverage_report(T1, E1, as_of=ref)
    assert set(all_domains) == {"catalog", "inventory", "orders", "customers", "shops", "warehouses", "finance"}
    assert all_domains["inventory"]["coverage_rate"] == 0.5
    assert all_domains["orders"]["covered_count"] == 0 and all_domains["orders"]["missing_ids"] == []

    # Later reference time makes the covered projection stale by fact time (>48h).
    later = datetime(2026, 12, 31, 12, 0, 0)
    stale = q.coverage_report(T1, E1, "inventory", as_of=later)
    assert stale["stale_ids"] == ["C-INV-A"] and stale["fresh"] is False


def test_scan_freshness_idempotent_replay_and_resolve_audit(m5_db):
    ing, proj, q = _setup(m5_db)
    ing.import_file("CON-WMS-01", "inventory", "a.jsonl", _inv_row("WMS-A", "2026-12-28T10:00:00+08:00"))
    ing.import_file("CON-WMS-01", "inventory", "b.jsonl", _inv_row("WMS-B", "2026-12-20T10:00:00+08:00"))
    summary = proj.project_pending(T1, E1, mapping_version="v1")
    assert summary.projected == 1 and summary.issues_created == 1
    issues = q.list_issues(T1, E1, data_domain="inventory")
    assert len(issues) == 1 and issues[0]["issue_type"] == "STALE" and issues[0]["status"] == "ISOLATED"
    stale_issue_id = issues[0]["issue_id"]
    # observed_at is current while source_updated_at is old: staleness uses fact time.
    assert issues[0]["detail_json"]["max_age_hours"] == 48

    ref = datetime(2026, 12, 29, 12, 0, 0)
    scan1 = q.scan_freshness(T1, E1, data_domain="inventory", as_of=ref)
    scan2 = q.scan_freshness(T1, E1, data_domain="inventory", as_of=ref)
    assert scan1["scanned"] == 2 and scan1["stale"] == 1
    assert scan1["issue_ids"] == scan2["issue_ids"] == [stale_issue_id]
    assert len(q.list_issues(T1, E1, data_domain="inventory")) == 1

    # Repair replay: fresh raw version + new projection; old issue kept as history.
    ing.import_file("CON-WMS-01", "inventory", "b2.jsonl", _inv_row("WMS-B", "2026-12-28T11:00:00+08:00", 20))
    repaired = proj.project_pending(T1, E1, mapping_version="v1")
    assert repaired.projected == 1
    report = q.coverage_report(T1, E1, "inventory", as_of=ref)
    assert report["expected_count"] == 2 and report["covered_count"] == 2
    assert report["coverage_rate"] == 1.0 and report["missing_ids"] == []
    assert report["fresh"] is True
    issues_after = q.list_issues(T1, E1, data_domain="inventory")
    assert len(issues_after) == 1 and issues_after[0]["status"] == "ISOLATED"

    trace = uuid4().hex
    resolved = q.resolve_issue(stale_issue_id, T1, E1, actor="U-1001", role_code="ADMIN", trace_id=trace)
    assert resolved["status"] == "RESOLVED" and resolved["resolved_at"] is not None
    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT action, detail_json FROM audit_log WHERE target=%s AND trace_id=%s",
                        (stale_issue_id, trace))
            audits = cur.fetchall()
    finally:
        root.close()
    assert len(audits) == 1 and audits[0][0] == "quality_issue_resolved"
    detail = json.loads(audits[0][1])
    assert detail["issue_type"] == "STALE" and detail["status"] == "RESOLVED"


def test_snapshot_rule_versions_coverage_summary_role_gate_and_immutable_retention(m5_db):
    ing, proj, q = _setup(m5_db)
    proj.register_mapping(T1, E1, "inventory", "C-INV-MISSING", "WMS", "WMS-MISSING")
    ing.import_file("CON-WMS-01", "inventory", "a.jsonl", _inv_row("WMS-A", "2026-12-28T10:00:00+08:00", 10))
    ing.import_file("CON-WMS-01", "inventory", "b.jsonl", _inv_row("WMS-B", "2026-12-28T11:00:00+08:00", 20))
    proj.project_pending(T1, E1, mapping_version="v1")

    snap = SnapshotService(m5_db)
    s1 = snap.build(T1, E1, AS_OF)
    assert s1["status"] == "READY"
    assert s1["coverage"]["inventory"]["expected_count"] == 3
    assert s1["coverage"]["inventory"]["covered_count"] == 2
    assert s1["coverage"]["inventory"]["missing_ids"] == ["C-INV-MISSING"]
    assert s1["freshness"]["domains"]["inventory"]["fresh"] is True
    assert s1["freshness"]["fresh"] is True and s1["freshness"]["stale_domains"] == []
    sources = snap.load_sources(s1["snapshot_id"])
    metric_sources = {x["source_id"] for x in sources if x["source_type"] == "METRIC"}
    assert metric_sources == {"supply:SP-2026-12-v1", "aftersales:RP-2026-12-v1", "metric_layer:v1"}
    assert s1["source_count"] == 3 + 2 * 2  # rule rows + 2 raw + 2 projections
    metrics = snap.load_metrics(s1["snapshot_id"])
    dims = {m["dimension_key"] for m in metrics if m["metric_key"] == "sku_on_hand_qty"}
    assert dims == {"sku=C-INV-A", "sku=C-INV-B"}  # missing canonical is not zero-filled
    total = next(m for m in metrics if m["metric_key"] == "inventory_available_total")
    assert str(total["value_decimal"]) == "30.000000"
    assert snap.verify_hash(s1["snapshot_id"]) is True

    with pytest.raises(AppError) as cov_err:
        snap.build(T1, E1, AS_OF, require_coverage=True)
    assert cov_err.value.code == ErrorCode.QUALITY_BLOCKED

    # Role validation on metric semantics.
    assert len(snap.load_metrics(s1["snapshot_id"], role_code="ANALYST")) == len(metrics)
    with pytest.raises(AppError) as role_err:
        snap.load_metrics(s1["snapshot_id"], role_code="SUPPORT")
    assert role_err.value.code == ErrorCode.ROLE_VIOLATION

    before = (s1["hash"], snap.load_sources(s1["snapshot_id"]), snap.load_metrics(s1["snapshot_id"]))
    # New raw + projection must not mutate old snapshot rows/hash/metrics.
    ing.import_file("CON-WMS-01", "inventory", "a2.jsonl", _inv_row("WMS-A", "2026-12-28T11:30:00+08:00", 15))
    repaired = proj.project_pending(T1, E1, mapping_version="v1")
    assert repaired.projected == 1
    assert snap.verify_hash(s1["snapshot_id"]) is True
    assert snap.get_snapshot(s1["snapshot_id"])["hash"] == before[0]
    assert snap.load_sources(s1["snapshot_id"]) == before[1]
    assert snap.load_metrics(s1["snapshot_id"]) == before[2]

    s2 = snap.build(T1, E1, AS_OF)
    total2 = next(m for m in snap.load_metrics(s2["snapshot_id"]) if m["metric_key"] == "inventory_available_total")
    assert str(total2["value_decimal"]) == "35.000000"
    assert snap.verify_hash(s2["snapshot_id"]) is True
    old_total = next(m for m in snap.load_metrics(s1["snapshot_id"]) if m["metric_key"] == "inventory_available_total")
    assert str(old_total["value_decimal"]) == "30.000000"
