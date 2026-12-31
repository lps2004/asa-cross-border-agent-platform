# -*- coding: utf-8 -*-
"""M19 contract: v5 validity fields and PLAN_EXPIRED at the Runtime API boundary."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.agents.execution import ExecutionControl
from app.decisions.service import ChangeService
from services.supply.service import SupplyService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}


def _stage(env):
    control = ExecutionControl(database=env["control_db"])
    run_id = control.create_run("SES-M19-API", "U-2001")
    supply = SupplyService(database=env["supply_db"])
    plan = supply.plan_replenishment("WH-US-01")
    skus = [s["sku_id"] for s in plan["suggestions"]]
    plan = supply.plan_replenishment("WH-US-01", sku_ids=skus)
    return ChangeService(env["control_db"], supply=supply).stage_replenishment(
        "SES-M19-API", run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"],
    )


def test_replenishment_api_returns_v5_validity_and_replan_diff(topology, m3_db, m4_env):
    stage = _stage(m4_env)
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))

    plan = client.get(f"/api/v1/replenishment/plan?warehouse_id=WH-US-01&compare_change_id={stage['change_id']}", headers=H_2001)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["policy_version"] == "SP-2027-04-v5"
    assert body["validity"]["proposal_ttl_minutes"] == 240
    assert body["validity"]["urgent_proposal_ttl_minutes"] == 60
    assert body["validity"]["ttl_note"]
    diff = body["replan_diff"]
    assert diff["compare_change_id"] == stage["change_id"]
    assert diff["old"]["snapshot_version"] == stage["snapshot_version"]
    assert diff["current"]["policy_version"] == "SP-2027-04-v5"
    assert isinstance(diff["lines"], list)

    wrong_wh = client.get(
        f"/api/v1/replenishment/plan?warehouse_id=WH-DE-01&compare_change_id={stage['change_id']}",
        headers={"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-1001"},
    )
    assert wrong_wh.status_code == 400 and wrong_wh.json()["error_code"] == "INVALID_ARGUMENT"
    missing = client.get(
        "/api/v1/replenishment/plan?warehouse_id=WH-US-01&compare_change_id=CHG-NOT-FOUND",
        headers=H_2001,
    )
    assert missing.status_code == 404


def test_api_decide_after_demand_expiry_returns_plan_expired(topology, m3_db, m4_env):
    stage = _stage(m4_env)
    conn = connect_root(m4_env["control_db"])
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE changes SET demand_valid_until=%s WHERE change_id=%s",
                ("2026-12-28 12:00:00", stage["change_id"]),
            )
    finally:
        conn.close()
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    resp = client.post(
        f"/api/v1/gates/{stage['gate_id']}/decision",
        headers=H_A01,
        json={"decision": "approve", "consumer_generation": stage["consumer_generation"]},
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "PLAN_EXPIRED"
    status = client.get(f"/api/v1/changes/{stage['change_id']}", headers=H_2001).json()
    assert status["status"] == "EXPIRED"
    assert status["blocked_reason"] == "PROPOSAL_EXPIRED"
