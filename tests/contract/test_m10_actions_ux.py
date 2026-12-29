# -*- coding: utf-8 -*-
"""M10-T1 contract/security tests: readable approval read model + executable queue scope."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agents.execution import ExecutionControl
from app.api.main import create_app
from app.decisions.service import ChangeService
from app.execution.service import ExecutionService
from app.execution.workbench import WorkbenchService
from app.infrastructure.util import now_db
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_EXEC = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-1005"}
H_ADMIN = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-1001"}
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
    stage = svc.changes.stage_replenishment(
        session_id, run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], now=now_db(),
    )
    return stage, skus


def test_readable_approval_summary_and_executable_queue_scope(topology, m3_db, m4_env):
    svc = _services(m4_env)
    session_id = "SES-M10-T1-E2E"
    run_id = svc.control.create_run(session_id, "U-2001")
    stage, skus = _stage_pending(svc, session_id, run_id)
    change_id, gate_id = stage["change_id"], stage["gate_id"]
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))

    # 1) Approver inbox includes readable summary and staged SKU items.
    managed = client.get("/api/v1/workbench/approvals?scope=managed", headers=H_A01)
    assert managed.status_code == 200, managed.text
    item = next(i for i in managed.json()["items"] if i["change_id"] == change_id)
    assert item["action"] == "replenishment" and item["action_label"] == "补货申请"
    assert item["target"] == "WH-US-01"
    assert item["write_actions"] == ["create_purchase_order_draft", "create_shipping_order"]
    assert item["write_action_labels"] == ["采购单草稿", "头程运输单"]
    assert item["staged_sku_ids"] == skus
    assert [x["sku_id"] for x in item["staged_items"]] == skus
    assert all("qty" in x and "est_cost_cents" in x for x in item["staged_items"])
    assert "WH-US-01" in item["summary"] and "SKU" in item["summary"]
    assert item["approved_sku_ids"] is None  # not decided yet

    # 2) Executable queue is restricted to EXECUTOR / ADMIN and tenant scope.
    forbidden_2001 = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_2001)
    assert forbidden_2001.status_code == 403
    forbidden_manager = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_A01)
    assert forbidden_manager.status_code == 403
    other_tenant = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_3001)
    assert other_tenant.status_code == 200
    assert all(i["change_id"] != change_id for i in other_tenant.json()["items"])
    # PENDING gate is not executable yet.
    before = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_EXEC)
    assert before.status_code == 200 and all(i["change_id"] != change_id for i in before.json()["items"])

    # 3) Partial approval records approved_sku_ids; executable queue shows apply window.
    decision = client.post(f"/api/v1/gates/{gate_id}/decision", headers=H_A01, json={
        "decision": "approve", "consumer_generation": stage["consumer_generation"],
        "decision_json": {"approved_sku_ids": [skus[0]]},
    })
    assert decision.status_code == 200, decision.text
    after = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_EXEC)
    assert after.status_code == 200
    listed = next(i for i in after.json()["items"] if i["change_id"] == change_id)
    assert listed["status"] == "APPROVED"
    assert listed["approved_sku_ids"] == [skus[0]]
    assert listed["apply_expires_at"] is not None
    assert listed["staged_sku_ids"] == skus
    admin_items = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_ADMIN)
    assert admin_items.status_code == 200 and any(i["change_id"] == change_id for i in admin_items.json()["items"])

    # 4) Change detail exposes same readable summary for lookup page.
    detail = client.get(f"/api/v1/changes/{change_id}", headers=H_2001)
    assert detail.status_code == 200, detail.text
    d = detail.json()
    assert d["action_label"] == "补货申请"
    assert d["write_action_labels"] == ["采购单草稿", "头程运输单"]
    assert d["summary"] and d["staged_sku_ids"] == skus
    assert d["approved_sku_ids"] == [skus[0]]

    # 5) Executor applies from queue; afterwards it disappears from executable queue.
    applied = client.post(f"/api/v1/changes/{change_id}/apply", headers=H_EXEC, json={})
    assert applied.status_code == 200, applied.text
    assert applied.json()["state"] == "SUCCEEDED"
    after_apply = client.get("/api/v1/workbench/approvals?scope=executable", headers=H_EXEC)
    assert all(i["change_id"] != change_id for i in after_apply.json()["items"])

    # 6) Executor can read tenant-scoped receipts/verifications after applying;
    #    ordinary users stay on their own records (no tenant read scope).
    receipts = client.get("/api/v1/workbench/receipts?scope=tenant", headers=H_EXEC)
    assert receipts.status_code == 200, receipts.text
    receipt = next(i for i in receipts.json()["items"] if i["change_id"] == change_id)
    assert receipt["action_label"] == "补货申请"
    assert receipt["write_action_labels"] == ["采购单草稿", "头程运输单"]
    forbidden_receipts = client.get("/api/v1/workbench/receipts?scope=tenant", headers=H_2001)
    assert forbidden_receipts.status_code == 403
    other_receipts = client.get("/api/v1/workbench/receipts?scope=tenant", headers=H_3001)
    assert other_receipts.status_code == 200
    assert all(i["change_id"] != change_id for i in other_receipts.json()["items"])
    verified = client.post(f"/api/v1/changes/{change_id}/verify", headers=H_EXEC)
    assert verified.status_code == 200, verified.text
    verifications = client.get("/api/v1/workbench/verifications?scope=tenant", headers=H_EXEC)
    assert verifications.status_code == 200
    verify = next(i for i in verifications.json()["items"] if i["change_id"] == change_id)
    assert verify["action_label"] == "补货申请"
    assert verify["verify_state"] == "OK"