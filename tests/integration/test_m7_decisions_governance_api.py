# -*- coding: utf-8 -*-
"""M7-T6 integration: alerts lifecycle, proposals comparison, observations, scoping."""
from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.decisions.alerts import AlertService
from app.decisions.proposals import ProposalService
from app.execution.effects import EffectRecordService
from app.infrastructure.db import business_connect

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_1001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-1001"}
H_3001 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3001"}


def test_alerts_claim_close_and_tenant_scope(topology, m3_db, m4_env):
    svc = AlertService(database=m3_db)
    alert, _ = svc.raise_alert(
        tenant_id="TNT-000001", env_id="ENV-000001", scene="replenishment_report",
        object_type="sku", object_id="SKU-001", window_key="2026-W01", rule_version="v1",
    )
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    listed = client.get("/api/v1/alerts", headers=H_2001)
    assert listed.status_code == 200
    assert [a["alert_id"] for a in listed.json()["items"]] == [alert["alert_id"]]

    claimed = client.post(f"/api/v1/alerts/{alert['alert_id']}/claim", headers=H_2001)
    assert claimed.status_code == 200 and claimed.json()["alert"]["status"] == "CLAIMED"
    assert claimed.json()["alert"]["claimed_by"] == "U-2001"
    other = client.post(f"/api/v1/alerts/{alert['alert_id']}/claim", headers=H_1001)
    assert other.status_code == 403 and other.json()["error_code"] == "FORBIDDEN"
    closed = client.post(f"/api/v1/alerts/{alert['alert_id']}/close", headers=H_2001)
    assert closed.status_code == 200 and closed.json()["alert"]["status"] == "CLOSED"
    # close is idempotent
    again = client.post(f"/api/v1/alerts/{alert['alert_id']}/close", headers=H_2001)
    assert again.status_code == 200 and again.json()["alert"]["status"] == "CLOSED"
    # another tenant sees nothing and cannot mutate
    assert client.get("/api/v1/alerts", headers=H_3001).json()["items"] == []
    assert client.post(f"/api/v1/alerts/{alert['alert_id']}/close", headers=H_3001).status_code == 404


def test_proposal_versions_and_observations_pending_data(topology, m3_db, m4_env):
    snap = None
    conn = business_connect("intel", m3_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot_id FROM analysis_snapshots WHERE tenant_id='TNT-000001' AND env_id='ENV-000001' AND status='READY' LIMIT 1")
            row = cur.fetchone()
            snap = row["snapshot_id"] if row else None
    finally:
        conn.close()
    assert snap, "m3_db fixture should seed a READY snapshot"
    psvc = ProposalService(database=m3_db)
    prop = psvc.create_candidate_comparison(
        tenant_id="TNT-000001", env_id="ENV-000001", snapshot_id=snap,
        candidates=[
            {"candidate_id": "C1", "hypothesis": "空运优先", "alternative": "空运", "cost_cents": 1000, "risk": "low", "evidence_refs": ["ev:1"]},
            {"candidate_id": "C2", "hypothesis": "海运优先", "alternative": "海运", "cost_cents": 600, "risk": "medium", "evidence_refs": ["ev:2"]},
        ],
    )
    eff = EffectRecordService(database=m3_db).create(
        tenant_id="TNT-000001", env_id="ENV-000001", metric_key="inventory_available_total",
        baseline={"value": 480, "unit": "qty"}, window={"days": 7},
        confounders=[{"key": "promo", "note": "none"}], change_id="CHG-M7-T6",
    )
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    got = client.get(f"/api/v1/proposals/{prop['proposal_id']}", headers=H_2001)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["snapshot_id"] == snap and len(body["candidates"]) == 2
    assert len(body["versions"]) == 1 and body["proposal"]["action"] == "create_purchase_order_draft"
    assert client.get(f"/api/v1/proposals/{prop['proposal_id']}", headers=H_3001).status_code == 404

    obs = client.get("/api/v1/observations", headers=H_2001)
    assert obs.status_code == 200
    items = obs.json()["items"]
    match = [x for x in items if x["effect_id"] == eff["effect_id"]]
    assert len(match) == 1
    assert match[0]["status"] == "PENDING_DATA" and match[0]["observed"] is None
    assert client.get("/api/v1/observations", headers=H_3001).json()["items"] == []
    pending = client.get("/api/v1/observations?status=PENDING_DATA", headers=H_2001)
    assert any(x["effect_id"] == eff["effect_id"] for x in pending.json()["items"])