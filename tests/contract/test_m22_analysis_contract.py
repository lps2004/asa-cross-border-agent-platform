# -*- coding: utf-8 -*-
"""M22 contract: PRODUCT_SELECTION accepted through the Runtime analysis API."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.worker import AnalysisWorker

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}


def test_analysis_api_accepts_product_selection_scene_and_returns_read_only_report(m3_db, m4_env):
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
            "question": "请做 WH-US-01 的选品评估",
            "warehouse_id": "WH-US-01",
            "scene": "PRODUCT_SELECTION",
        },
    )
    assert submitted.status_code == 202, submitted.text
    analysis_id = submitted.json()["analysis_id"]

    detail = client.get(f"/api/v1/analyses/{analysis_id}", headers=H_2001)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["status"] == "COMPLETED"
    assert detail_body["scene"] == "PRODUCT_SELECTION"
    nodes = {n["agent_role"]: n["status"] for n in detail_body["nodes"]}
    assert nodes["replenishment"] == "COMPLETED"
    assert nodes["synthesis"] == "COMPLETED" and nodes["review"] == "COMPLETED"

    report = client.get(f"/api/v1/analyses/{analysis_id}/report", headers=H_2001)
    assert report.status_code == 200, report.text
    body = report.json()
    payload = body["report"]["payload"]
    assert payload["title"] == "WH-US-01 选品评估报告（演示市场快照）"
    assert payload["scope"]["policy_version"] == "SELECTION-2027-01-v1"
    assert payload["scope"]["market_snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert len(payload["findings"]) == 12
    assert all("offer_id" in f and "sku_id" not in f for f in payload["findings"])
    assert body["citations"]
    assert body["task_status"] == "COMPLETED"

    cross = client.get(f"/api/v1/analyses/{analysis_id}/report", headers=H_3004)
    assert cross.status_code == 404
