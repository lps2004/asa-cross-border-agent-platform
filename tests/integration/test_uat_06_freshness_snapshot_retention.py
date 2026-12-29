# -*- coding: utf-8 -*-
"""UAT-06: freshness judges fact time (not observation time) and old snapshots remain immutable."""
from __future__ import annotations

import json
from datetime import datetime

from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.import_service import ImportService
from app.metrics.service import SnapshotService
from app.projections.service import ProjectionService
from app.quality.service import QualityService
import pytest
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


def _row(external_id: str, source_updated_at: str, qty: int) -> bytes:
    return json.dumps({
        "entity_type": "inventory", "external_id": external_id,
        "payload": {"warehouse_id": "WH-US-01", "on_hand_qty": qty, "in_transit_qty": 0, "reserved_qty": 0},
        "source_updated_at": source_updated_at, "as_of": AS_OF,
    }, ensure_ascii=False).encode("utf-8") + b"\n"


def test_stale_fact_with_fresh_observation_blocks_new_snapshot_and_keeps_old_report(m5_db):
    svc = ConnectorService(m5_db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    imp, proj, q = ImportService(m5_db), ProjectionService(m5_db), QualityService(m5_db)
    snap = SnapshotService(m5_db)
    proj.register_mapping(T1, E1, "inventory", "C-INV-A", "WMS", "WMS-A")

    imp.import_file("CON-WMS-01", "inventory", "fresh.jsonl", _row("WMS-A", "2026-12-28T10:00:00+08:00", 10))
    assert proj.project_pending(T1, E1, mapping_version="v1").projected == 1
    old = snap.build(T1, E1, AS_OF)
    assert old["status"] == "READY" and old["freshness"]["fresh"] is True
    old_hash, old_sources, old_metrics = old["hash"], snap.load_sources(old["snapshot_id"]), snap.load_metrics(old["snapshot_id"])
    old_total = next(m for m in old_metrics if m["metric_key"] == "inventory_available_total")

    # Late-arriving old fact: observed now, but source_updated_at is >48h before as_of.
    imp.import_file("CON-WMS-01", "inventory", "stale.jsonl", _row("WMS-A", "2026-12-20T10:00:00+08:00", 5))
    summary = proj.project_pending(T1, E1, mapping_version="v1")
    assert summary.projected == 0 and summary.issues_created == 1
    issues = q.list_issues(T1, E1, data_domain="inventory")
    stale_issue = next(i for i in issues if i["issue_type"] == "STALE" and i["status"] == "ISOLATED")
    assert stale_issue["detail_json"]["max_age_hours"] == 48
    assert stale_issue["detail_json"]["source_updated_at"].startswith("2026-12-20T10:00:00")

    ref = datetime(2026, 12, 28, 12, 0, 0)
    scan = q.scan_freshness(T1, E1, data_domain="inventory", as_of=ref)
    assert scan["scanned"] == 1 and scan["stale"] == 1
    # Fresh observation timestamp does not mask stale fact time.
    conn = connect_root(m5_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT source_updated_at, observed_at, as_of FROM raw_records ORDER BY version DESC LIMIT 1")
            s, obs, as_of = cur.fetchone()
    finally:
        conn.close()
    assert str(s) == "2026-12-20 10:00:00" and str(obs) != str(s) and str(as_of) == "2026-12-28 12:00:00"

    # Replenishment/analysis remains blocked by the isolated stale issue.
    with pytest.raises(AppError) as blocked:
        snap.build(T1, E1, AS_OF, require_coverage=True)
    assert blocked.value.code == ErrorCode.QUALITY_BLOCKED
    assert q.blocking_issues(T1, E1)

    # Existing report/snapshot is retained byte-for-byte.
    assert snap.verify_hash(old["snapshot_id"]) is True
    assert snap.get_snapshot(old["snapshot_id"])["hash"] == old_hash
    assert snap.load_sources(old["snapshot_id"]) == old_sources
    assert snap.load_metrics(old["snapshot_id"]) == old_metrics
    old_now = next(m for m in snap.load_metrics(old["snapshot_id"]) if m["metric_key"] == "inventory_available_total")
    assert str(old_now["value_decimal"]) == str(old_total["value_decimal"]) == "10.000000"

    # Repair with a fresh source fact; resolve stale issue; new snapshot reflects new value only.
    imp.import_file("CON-WMS-01", "inventory", "fixed.jsonl", _row("WMS-A", "2026-12-28T11:30:00+08:00", 20))
    repaired = proj.project_pending(T1, E1, mapping_version="v1")
    assert repaired.projected == 1
    q.resolve_issue(stale_issue["issue_id"], T1, E1)
    fresh = snap.build(T1, E1, AS_OF, require_coverage=True)
    assert fresh["freshness"]["fresh"] is True
    assert fresh["coverage"]["inventory"]["coverage_rate"] == 1.0
    fresh_total = next(m for m in snap.load_metrics(fresh["snapshot_id"]) if m["metric_key"] == "inventory_available_total")
    assert str(fresh_total["value_decimal"]) == "20.000000"
    # Old snapshot remains immutable and still reports 10.
    assert snap.verify_hash(old["snapshot_id"]) is True
    old_after = next(m for m in snap.load_metrics(old["snapshot_id"]) if m["metric_key"] == "inventory_available_total")
    assert str(old_after["value_decimal"]) == "10.000000"
