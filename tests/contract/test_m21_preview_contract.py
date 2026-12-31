# -*- coding: utf-8 -*-
"""M21 contract: read-only execution preview boundary at the Runtime API."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.agents.execution import ExecutionControl
from app.api.main import create_app
from app.decisions.service import ChangeService
from services.supply.service import SupplyService

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}


def _stage(env):
    control = ExecutionControl(database=env["control_db"])
    run_id = control.create_run("SES-M21-CONTRACT", "U-2001")
    supply = SupplyService(database=env["supply_db"])
    plan = supply.plan_replenishment("WH-US-01")
    skus = [s["sku_id"] for s in plan["suggestions"]]
    plan = supply.plan_replenishment("WH-US-01", sku_ids=skus)
    return ChangeService(env["control_db"], supply=supply).stage_replenishment(
        "SES-M21-CONTRACT", run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"],
    )


def test_preview_api_contract_and_read_only_boundary(topology, m3_db, m4_env):
    stage = _stage(m4_env)
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    resp = client.get(f"/api/v1/changes/{stage['change_id']}/preview", headers=H_2001)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    for key in (
        "change_id", "action", "execution_state", "preview_level", "execution_ready",
        "blocking_reasons", "scope_basis", "approved_sku_ids", "approved_amount_cents",
        "validity", "plan_comparison", "expected_writes", "budget", "supplier_risks",
        "citations", "assumptions", "writes_performed", "generated_at",
    ):
        assert key in body
    assert body["change_id"] == stage["change_id"]
    assert body["preview_level"] in ("BASIC", "FULL")
    assert isinstance(body["execution_ready"], bool)
    assert isinstance(body["blocking_reasons"], list)
    assert body["expected_writes"]["writes_performed"] == 0
    assert body["writes_performed"] == 0
    for po in body["expected_writes"].get("purchase_orders", []):
        assert "draft_key" in po and "po_no" not in po

    unauth = client.get(f"/api/v1/changes/{stage['change_id']}/preview")
    assert unauth.status_code == 401
    missing = client.get("/api/v1/changes/CHG-NOT-FOUND/preview", headers=H_2001)
    assert missing.status_code == 404
    assert "get" in client.get("/openapi.json").json()["paths"]["/api/v1/changes/{change_id}/preview"]
