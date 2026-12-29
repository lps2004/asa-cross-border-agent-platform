# -*- coding: utf-8 -*-
"""M7-T6 e2e: pending change -> API approval -> server X01 apply -> receipt/verify/reconcile -> observation."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agents.execution import ExecutionControl
from app.api.main import create_app
from app.decisions.service import ChangeService
from app.execution.effects import EffectRecordService
from app.execution.service import ExecutionService
from app.execution.workbench import WorkbenchService
from app.infrastructure.util import now_db
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_APPROVER = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_2002 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2002"}
H_3001 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3001"}
AS_OF = "2026-12-28T12:00:00+08:00"


def _services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    crm = CrmTicketService(env["crm_path"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    execution = ExecutionService(env["control_db"], supply=supply, trade=trade, crm=crm)
    workbench = WorkbenchService(env["control_db"], execution=execution)
    control = ExecutionControl(database=env["control_db"])
    return SimpleNamespace(supply=supply, trade=trade, crm=crm, changes=changes,
                           execution=execution, workbench=workbench, control=control)


def _stage_pending(svc, session_id: str, run_id: str):
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = sorted(s["sku_id"] for s in plan["suggestions"])
    assert len(skus) >= 2
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    now = now_db()
    stage = svc.changes.stage_replenishment(
        session_id, run_id, "U-2001", "WH-US-01", skus, plan_calc_id=plan["plan_calc_id"], now=now,
    )
    return stage, skus


def test_pending_change_approve_apply_verify_and_observation(topology, m3_db, m4_env):
    svc = _services(m4_env)
    session_id = "SES-M7-T6-E2E"
    run_id = svc.control.create_run(session_id, "U-2001")
    stage, skus = _stage_pending(svc, session_id, run_id)
    change_id = stage["change_id"]
    gate_id = stage["gate_id"]

    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))

    # Cannot apply before approval; forged role/body fields are rejected.
    early = client.post(f"/api/v1/changes/{change_id}/apply", headers=H_2001, json={})
    assert early.status_code == 400 and early.json()["error_code"] == "GATE_NOT_APPROVED"
    forged_role = client.post(f"/api/v1/changes/{change_id}/apply", headers=H_2001, json={"actor_role": "X01"})
    assert forged_role.status_code == 400 and forged_role.json()["error_code"] == "INVALID_ARGUMENT"
    forged_actor = client.post(f"/api/v1/gates/{gate_id}/decision", headers=H_APPROVER, json={
        "decision": "approve", "consumer_generation": stage["consumer_generation"], "decided_by": "U-2001",
    })
    assert forged_actor.status_code == 400 and forged_actor.json()["error_code"] == "INVALID_ARGUMENT"

    # Non-manager, other user and other tenant cannot decide.
    non_manager = client.post(f"/api/v1/gates/{gate_id}/decision", headers=H_2002, json={
        "decision": "approve", "consumer_generation": stage["consumer_generation"],
    })
    assert non_manager.status_code == 403
    other_tenant = client.post(f"/api/v1/gates/{gate_id}/decision", headers=H_3001, json={
        "decision": "approve", "consumer_generation": stage["consumer_generation"],
    })
    assert other_tenant.status_code == 404

    approved_skus = sorted(skus)[:2]
    decision = client.post(f"/api/v1/gates/{gate_id}/decision", headers=H_APPROVER, json={
        "decision": "approve", "consumer_generation": stage["consumer_generation"],
        "decision_json": {"approved_sku_ids": approved_skus},
    })
    assert decision.status_code == 200, decision.text
    dec = decision.json()
    assert dec["gate_status"] == "APPROVED" and dec["change_status"] == "APPROVED"
    assert dec["decided_by"] == "A-01" and dec["decided_via"] == "api"

    applied = client.post(f"/api/v1/changes/{change_id}/apply", headers=H_2001, json={})
    assert applied.status_code == 200, applied.text
    out = applied.json()
    assert out["state"] == "SUCCEEDED" and out["reused"] is False
    assert sorted(out["receipt"]["approved_sku_ids"]) == approved_skus
    assert out["receipt"]["write_actions"] == ["create_purchase_order_draft", "create_shipping_order"]

    # Replay is idempotent: no duplicate purchase orders.
    replay = client.post(f"/api/v1/changes/{change_id}/apply", headers=H_2001, json={})
    assert replay.status_code == 200 and replay.json()["reused"] is True
    conn = connect_root(m4_env["supply_db"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM purchase_orders WHERE idempotency_key=%s", (change_id,))
            po_rows = int(cur.fetchone()[0])
    finally:
        conn.close()
    assert po_rows == len(out["receipt"]["purchase_orders"])

    polled = client.post(f"/api/v1/changes/{change_id}/poll-receipt", headers=H_2001)
    assert polled.status_code == 200 and polled.json()["state"] == "SUCCEEDED"
    verified = client.post(f"/api/v1/changes/{change_id}/verify", headers=H_2001)
    assert verified.status_code == 200 and verified.json()["verify_state"] == "OK"
    change = client.get(f"/api/v1/changes/{change_id}", headers=H_2001)
    assert change.status_code == 200 and change.json()["status"] == "APPLIED"

    receipts = client.get("/api/v1/workbench/receipts", headers=H_2001)
    assert receipts.status_code == 200
    assert any(r["change_id"] == change_id for r in receipts.json()["items"])
    verifications = client.get("/api/v1/workbench/verifications", headers=H_2001)
    assert any(v["change_id"] == change_id for v in verifications.json()["items"])
    reconcile = client.get("/api/v1/workbench/reconcile", headers=H_2001)
    assert reconcile.status_code == 200 and isinstance(reconcile.json(), dict)

    effect = EffectRecordService(database=m3_db).create(
        tenant_id="TNT-000001", env_id="ENV-000001", metric_key="inventory_available_total",
        baseline={"value": 480, "unit": "qty"}, window={"days": 7},
        confounders=[], change_id=change_id,
    )
    observations = client.get("/api/v1/observations?change_id=" + change_id, headers=H_2001)
    assert observations.status_code == 200
    items = observations.json()["items"]
    assert len(items) == 1 and items[0]["effect_id"] == effect["effect_id"]
    assert items[0]["status"] == "PENDING_DATA" and items[0]["observed"] is None
    assert client.get(f"/api/v1/changes/{change_id}", headers=H_2002).status_code == 403