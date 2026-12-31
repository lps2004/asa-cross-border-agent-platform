# -*- coding: utf-8 -*-
"""M7-T5 integration: submit analysis -> background run -> query/report/evidence/collaboration."""
from __future__ import annotations

import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_2002 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2002"}

TERMINAL = {"COMPLETED", "DEGRADED", "BLOCKED", "FAILED"}


@pytest.fixture()
def clean_events(topology):
    control_db = topology["control"]["test_name"]
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            cur.execute("TRUNCATE TABLE events")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()
    yield control_db


def _wait_done(client: TestClient, analysis_id: str, timeout: float = 45.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        r = client.get(f"/api/v1/analyses/{analysis_id}", headers=H_2001)
        if r.status_code == 200:
            last = r.json()
            if last["status"] in TERMINAL:
                return last
        time.sleep(0.15)
    raise AssertionError(f"analysis did not finish: {last}")


def test_submit_background_analysis_then_query_report_evidence_and_collaboration(topology, m3_db, m4_env, clean_events):
    app = create_app(database=m3_db, control_database=m4_env["control_db"])
    client = TestClient(app)
    resp = client.post("/api/v1/analyses", headers=H_2001, json={
        "question": "请给出 WH-US-01 的补货建议", "warehouse_id": "WH-US-01", "scene": "REPLENISHMENT",
    })
    assert resp.status_code == 202, resp.text
    accepted = resp.json()
    assert accepted["status"] == "QUEUED"
    assert {"analysis_id", "run_id", "session_id"} <= set(accepted)

    detail = _wait_done(client, accepted["analysis_id"])
    assert detail["status"] == "COMPLETED", detail
    assert detail["summary"] and detail["plan_version"] == 1
    assert detail["budget"].get("limits", {}).get("max_tool_calls") == 32
    assert any(n["agent_role"] == "synthesis" and n["status"] == "COMPLETED" for n in detail["nodes"])

    report = client.get(f"/api/v1/analyses/{accepted['analysis_id']}/report", headers=H_2001)
    assert report.status_code == 200, report.text
    rep = report.json()
    assert rep["report"]["summary"] and rep["claims"]
    assert rep["citations"] and isinstance(rep["report"]["payload"], dict)

    evidence = client.get(f"/api/v1/analyses/{accepted['analysis_id']}/evidence", headers=H_2001)
    assert evidence.status_code == 200
    assert evidence.json()["evidence_refs"]
    assert isinstance(evidence.json()["query_audits"], list)

    collab = client.get(f"/api/v1/analyses/{accepted['analysis_id']}/collaboration", headers=H_2001)
    assert collab.status_code == 200
    trace = collab.json()
    assert [p["plan_version"] for p in trace["plans"]] == [1]
    assert trace["plans"][0]["messages"] and trace["plans"][0]["artifacts"]
    assert trace["plans"][0]["nodes"]["review"]["status"] == "COMPLETED"

    listed = client.get("/api/v1/analyses", headers=H_2001)
    assert listed.status_code == 200 and listed.json()["total"] == 1
    assert listed.json()["items"][0]["analysis_id"] == accepted["analysis_id"]
    assert listed.json()["items"][0]["scene"] == "REPLENISHMENT"

    # Other user in the same tenant/env cannot see or access this analysis.
    assert client.get("/api/v1/analyses", headers=H_2002).json()["total"] == 0
    for suffix in ("", "/report", "/evidence", "/collaboration"):
        denied = client.get(f"/api/v1/analyses/{accepted['analysis_id']}{suffix}", headers=H_2002)
        assert denied.status_code == 404 and denied.json()["error_code"] == "OBJECT_NOT_FOUND"


def test_submit_validation_rejects_mode_mismatch_forged_identity_and_foreign_session(topology, m3_db, m4_env, clean_events):
    app = create_app(database=m3_db, control_database=m4_env["control_db"])
    client = TestClient(app)
    base = {"question": "补货", "warehouse_id": "WH-US-01", "scene": "REPLENISHMENT"}

    mismatch = client.post("/api/v1/analyses", headers=H_2001, json={**base, "mode": "scripted"})
    assert mismatch.status_code == 400 and mismatch.json()["error_code"] == "INVALID_ARGUMENT"

    forged = client.post("/api/v1/analyses", headers=H_2001, json={**base, "analysis_id": "ANL-FORGED"})
    assert forged.status_code == 400 and forged.json()["error_code"] == "INVALID_ARGUMENT"

    forged_user = client.post("/api/v1/analyses", headers=H_2001, json={**base, "user_id": "U-2002"})
    assert forged_user.status_code in (400, 403)
    assert forged_user.json()["error_code"] in ("FORBIDDEN", "INVALID_ARGUMENT")

    out_scope = client.post("/api/v1/analyses", headers=H_2001, json={**base, "warehouse_id": "WH-DE-01"})
    assert out_scope.status_code == 403 and out_scope.json()["error_code"] == "FORBIDDEN"

    conn = connect_root(m4_env["control_db"])
    try:
        with conn.cursor() as cur:
            now = datetime(2026, 12, 29, 10, 0, 0)
            cur.execute(
                "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) VALUES (%s,%s,%s,%s)",
                ("SES-OTHER-U2002", "U-2002", now, now),
            )
    finally:
        conn.close()
    foreign = client.post("/api/v1/analyses", headers=H_2001, json={**base, "session_id": "SES-OTHER-U2002"})
    assert foreign.status_code == 403 and foreign.json()["error_code"] == "FORBIDDEN"