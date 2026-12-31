# -*- coding: utf-8 -*-
"""M21 integration tests: read-only execution preview API + auth + zero side effects."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agents.execution import ExecutionControl
from app.api.main import create_app
from app.decisions.service import ChangeService
from app.infrastructure.util import now_db
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_EXEC = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-1005"}
H_4001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-4001"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}
AS_OF = "2026-12-28T12:00:00+08:00"
REFUND_AS_OF = "2026-11-24T12:00:00+08:00"
ORDER_R1 = ("SO-20261120-0001", "U-4001", [{"item_id": 2, "qty": 1}])


def _services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    control = ExecutionControl(database=env["control_db"])
    return SimpleNamespace(supply=supply, trade=trade, changes=changes, control=control)


def _stage_replenishment(svc, session_id: str, *, now=None) -> dict:
    now = now or now_db()
    run_id = svc.control.create_run(session_id, "U-2001")
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = sorted(s["sku_id"] for s in plan["suggestions"])
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    return svc.changes.stage_replenishment(
        session_id, run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], as_of=AS_OF, now=now,
    )


def _counts(env) -> tuple:
    result = []
    for db, tables in (
        (env["control_db"], ("changes", "gates", "tasks", "executions", "attempts", "events", "audit_log")),
        (env["supply_db"], (
            "purchase_orders", "purchase_order_lines", "shipping_orders", "shipping_order_lines",
            "replenish_executions", "audit_log",
        )),
    ):
        conn = connect_root(db)
        try:
            with conn.cursor() as cur:
                for table in tables:
                    cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                    result.append((db, table, int(cur.fetchone()[0])))
        finally:
            conn.close()
    return tuple(result)


def _expected_groups(lines: list[dict]) -> tuple[list[dict], list[dict]]:
    po_groups: dict[str, list[dict]] = {}
    so_groups: dict[tuple[str, str], list[dict]] = {}
    for line in sorted(lines, key=lambda item: str(item["sku_id"])):
        po_groups.setdefault(str(line["supplier_id"]), []).append(line)
        so_groups.setdefault((str(line["supplier_id"]), str(line["transport"])), []).append(line)
    pos = []
    for supplier_id in sorted(po_groups):
        group = po_groups[supplier_id]
        pos.append({
            "supplier_id": supplier_id,
            "total_qty": sum(int(item["qty"]) for item in group),
            "total_amount_cents": sum(int(item["qty"]) * int(item["unit_cost_cents"]) for item in group),
            "skus": [[item["sku_id"], int(item["qty"])] for item in group],
        })
    sos = []
    for supplier_id, transport in sorted(so_groups):
        group = so_groups[(supplier_id, transport)]
        sos.append({
            "supplier_id": supplier_id,
            "transport": transport,
            "skus": [[item["sku_id"], int(item["qty"])] for item in group],
        })
    return pos, sos


def test_preview_pending_partial_approved_matches_actual_receipt_and_never_writes(
    topology, m3_db, m4_env,
):
    svc = _services(m4_env)
    stage = _stage_replenishment(svc, "SES-M21-PREVIEW")
    change_id, gate_id = stage["change_id"], stage["gate_id"]
    all_lines = stage["payload"]["lines"]
    all_skus = sorted(line["sku_id"] for line in all_lines)
    partial = all_skus[:2]
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))

    # 1) Pending preview: requested-all scope, not executable, read-only, legacy policy reference only.
    before = _counts(m4_env)
    pending = client.get(f"/api/v1/changes/{change_id}/preview", headers=H_2001)
    assert pending.status_code == 200, pending.text
    p = pending.json()
    assert p["action"] == "replenishment" and p["action_label"] == "补货申请"
    assert p["preview_level"] == "FULL" and p["writes_performed"] == 0
    assert p["execution_ready"] is False
    assert any(item["code"] == "GATE_NOT_APPROVED" for item in p["blocking_reasons"])
    assert p["scope_basis"] == "REQUESTED_ALL"
    assert p["approved_sku_ids"] == all_skus
    assert p["approved_amount_cents"] == sum(int(l["qty"]) * int(l["unit_cost_cents"]) for l in all_lines)
    assert p["writes_performed"] == 0 and p["expected_writes"]["writes_performed"] == 0
    assert p["plan_comparison"]["policy_mismatch"] is True
    assert p["plan_comparison"]["reference_only"] is True
    assert p["plan_comparison"]["comparable"] is False
    exp_pos, exp_sos = _expected_groups(all_lines)
    got_pos = [{
        "supplier_id": po["supplier_id"], "total_qty": po["total_qty"],
        "total_amount_cents": po["total_amount_cents"],
        "skus": [[line["sku_id"], line["qty"]] for line in po["lines"]],
    } for po in p["expected_writes"]["purchase_orders"]]
    got_sos = [{
        "supplier_id": so["supplier_id"], "transport": so["transport_mode"],
        "skus": [[line["sku_id"], line["qty"]] for line in so["lines"]],
    } for so in p["expected_writes"]["shipping_orders"]]
    assert got_pos == exp_pos and got_sos == exp_sos
    assert all("po_no" not in po for po in p["expected_writes"]["purchase_orders"])
    assert p["budget"]["budget_ok"] is True
    assert _counts(m4_env) == before

    # 2) Partial approval via real API; preview uses approved_sku_ids and becomes ready.
    approved = client.post(f"/api/v1/gates/{gate_id}/decision", headers=H_A01, json={
        "decision": "approve", "consumer_generation": stage["consumer_generation"],
        "decision_json": {"approved_sku_ids": partial},
    })
    assert approved.status_code == 200, approved.text
    after_approve = _counts(m4_env)
    preview_res = client.get(f"/api/v1/changes/{change_id}/preview", headers=H_EXEC)
    assert preview_res.status_code == 200, preview_res.text
    preview = preview_res.json()
    assert preview["scope_basis"] == "GATE_DECISION"
    assert preview["approved_sku_ids"] == sorted(partial)
    selected_lines = [line for line in all_lines if line["sku_id"] in set(partial)]
    expected_amount = sum(int(l["qty"]) * int(l["unit_cost_cents"]) for l in selected_lines)
    assert preview["approved_amount_cents"] == expected_amount
    assert preview["budget"]["total_cost_cents"] == expected_amount
    assert preview["execution_ready"] is True, preview["blocking_reasons"]
    assert preview["blocking_reasons"] == []
    assert preview["plan_comparison"]["policy_mismatch"] is True
    exp_pos, exp_sos = _expected_groups(selected_lines)
    got_pos = [{
        "supplier_id": po["supplier_id"], "total_qty": po["total_qty"],
        "total_amount_cents": po["total_amount_cents"],
        "skus": [[line["sku_id"], line["qty"]] for line in po["lines"]],
    } for po in preview["expected_writes"]["purchase_orders"]]
    got_sos = [{
        "supplier_id": so["supplier_id"], "transport": so["transport_mode"],
        "skus": [[line["sku_id"], line["qty"]] for line in so["lines"]],
    } for so in preview["expected_writes"]["shipping_orders"]]
    assert got_pos == exp_pos and got_sos == exp_sos
    assert _counts(m4_env) == after_approve

    # 3) Actual execute matches preview groups (names/IDs allocated only at execute time).
    applied = client.post(f"/api/v1/changes/{change_id}/apply", headers=H_EXEC, json={})
    assert applied.status_code == 200, applied.text
    out = applied.json()
    assert out["state"] == "SUCCEEDED"
    receipt = out["receipt"]
    assert receipt["approved_sku_ids"] == sorted(partial)
    receipt_pos = [{
        "supplier_id": po["supplier_id"], "total_qty": sum(l["qty"] for l in po["lines"]),
        "total_amount_cents": po["total_amount_cents"],
        "skus": [[line["sku_id"], line["qty"]] for line in po["lines"]],
    } for po in receipt["purchase_orders"]]
    receipt_sos = [{
        "supplier_id": so["supplier_id"], "transport": so["transport_mode"],
        "skus": [[line["sku_id"], line["qty"]] for line in so["lines"]],
    } for so in receipt["shipping_orders"]]
    assert receipt_pos == got_pos and receipt_sos == got_sos

    # 4) After execution preview reflects already-applied and stays read-only.
    after_apply = _counts(m4_env)
    after = client.get(f"/api/v1/changes/{change_id}/preview", headers=H_EXEC)
    assert after.status_code == 200, after.text
    body = after.json()
    assert body["execution_ready"] is False
    assert any(item["code"] == "CHANGE_NOT_APPLYABLE" for item in body["blocking_reasons"])
    assert _counts(m4_env) == after_apply


def test_preview_expired_demand_reports_plan_expired_without_writes(topology, m3_db, m4_env):
    svc = _services(m4_env)
    stage = _stage_replenishment(svc, "SES-M21-EXPIRED", now=now_db() - timedelta(hours=6))
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    before = _counts(m4_env)
    res = client.get(f"/api/v1/changes/{stage['change_id']}/preview", headers=H_2001)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["execution_ready"] is False
    assert any(item["code"] == "PLAN_EXPIRED" for item in body["blocking_reasons"])
    assert body["validity"]["validity_state"] == "EXPIRED"
    assert body["validity"]["expired_reason"] == "PROPOSAL_EXPIRED"
    assert body["validity"]["replan_available"] is True
    assert _counts(m4_env) == before


def test_preview_basic_refund_and_auth_boundaries(topology, m3_db, m4_env):
    svc = _services(m4_env)
    run_id = svc.control.create_run("SES-M21-REFUND", "U-4001")
    order_no, user_id, items = ORDER_R1
    refund = svc.changes.stage_refund(
        "SES-M21-REFUND", run_id, user_id, order_no, "quality", items,
        as_of=REFUND_AS_OF, now=now_db(),
    )
    # Reassign only the control-ledger owner to a seeded API principal so the
    # read-model contract can be exercised through the authenticated HTTP entry.
    conn = connect_root(m4_env["control_db"])
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE changes SET user_id=%s WHERE change_id=%s", ("U-2001", refund["change_id"]))
            cur.execute("UPDATE sessions SET user_id=%s WHERE session_id=%s", ("U-2001", "SES-M21-REFUND"))
    finally:
        conn.close()
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    before = _counts(m4_env)
    res = client.get(f"/api/v1/changes/{refund['change_id']}/preview", headers=H_2001)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["action"] == "refund" and body["preview_level"] == "BASIC"
    assert body["execution_ready"] is False
    assert any(item["code"] == "GATE_NOT_APPROVED" for item in body["blocking_reasons"])
    assert body["expected_writes"]["write_actions"] == ["refund"]
    assert body["expected_writes"]["purchase_orders"] == []
    assert body["plan_comparison"] is None and body["supplier_risks"] == []
    assert body["writes_performed"] == 0 and _counts(m4_env) == before

    missing = client.get(f"/api/v1/changes/{refund['change_id']}/preview")
    assert missing.status_code == 401 and set(missing.json()) == {"error_code", "message", "trace_id"}
    cross = client.get(f"/api/v1/changes/{refund['change_id']}/preview", headers=H_3004)
    assert cross.status_code == 404 and cross.json()["error_code"] == "OBJECT_NOT_FOUND"
    not_found = client.get("/api/v1/changes/CHG-NOPE/preview", headers=H_2001)
    assert not_found.status_code == 404 and not_found.json()["error_code"] == "OBJECT_NOT_FOUND"
