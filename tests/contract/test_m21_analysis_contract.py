# -*- coding: utf-8 -*-
"""M21 contract: REPLENISHMENT_PLAN accepted through the Runtime analysis API."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.worker import AnalysisWorker

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}


def test_analysis_api_accepts_replenishment_plan_scene_and_returns_read_only_report(m3_db, m4_env):
    worker = AnalysisWorker(
        database=m3_db, control_database=m4_env["control_db"], start_background=False,
    )
    client = TestClient(create_app(
        database=m3_db, control_database=m4_env["control_db"], analysis_worker=worker,
    ))
    submitted = client.post(
        "/api/v1/analyses",
        headers=H_2001,
        json={
            "question": "请做 WH-US-01 的补货规划",
            "warehouse_id": "WH-US-01",
            "scene": "REPLENISHMENT_PLAN",
        },
    )
    assert submitted.status_code == 202, submitted.text
    analysis_id = submitted.json()["analysis_id"]

    detail = client.get(f"/api/v1/analyses/{analysis_id}", headers=H_2001)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["status"] == "COMPLETED"
    assert detail_body["scene"] == "REPLENISHMENT_PLAN"
    nodes = {n["agent_role"]: n["status"] for n in detail_body["nodes"]}
    assert nodes["replenishment"] == "COMPLETED"
    assert nodes["synthesis"] == "COMPLETED" and nodes["review"] == "COMPLETED"

    report = client.get(f"/api/v1/analyses/{analysis_id}/report", headers=H_2001)
    assert report.status_code == 200, report.text
    body = report.json()
    payload = body["report"]["payload"]
    assert payload["title"] == "WH-US-01 补货规划报告（v5 规则基准 + 履约风险）"
    assert payload["scope"]["policy_version"] == "SP-2027-04-v5"
    assert len(payload["findings"]) == 6
    assert [f["suggested_qty"] for f in payload["findings"]] == [40, 40, 10, 10, 20, 20]
    assert body["citations"]
    assert body["task_status"] == "COMPLETED"

    cross = client.get(f"/api/v1/analyses/{analysis_id}/report", headers=H_3004)
    assert cross.status_code == 404
