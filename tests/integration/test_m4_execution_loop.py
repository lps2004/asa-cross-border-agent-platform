# -*- coding: utf-8 -*-
"""M4 integration: 5 controlled write actions, gates, UNKNOWN/recovery, verify, reconcile, workbench."""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pymysql
import pytest

from app.agents.execution import ExecutionControl
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.service import ExecutionService
from app.execution.workbench import WorkbenchService
from app.tools.execution_handlers import build_execution_handlers
from app.tools.handlers import build_default_handlers
from app.tools.models import ToolContext
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"
NOW = datetime(2026, 12, 28, 12, 0)
REFUND_AS_OF = "2026-11-24T12:00:00+08:00"
REFUND_NOW = datetime(2026, 11, 24, 12, 0)

ORDER_R1 = ("SO-20261120-0001", "U-4001", [{"item_id": 2, "qty": 1}])
ORDER_R2 = (
    "SO-20261120-0011", "U-4003",
    [{"item_id": 31, "qty": 1}, {"item_id": 32, "qty": 2}, {"item_id": 33, "qty": 1}],
)
ORDER_ADDR = ("SO-20261120-0022", "U-4006")
ORDER_TICKET = ("SO-20261120-0033", "U-4001")


def _services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    crm = CrmTicketService(env["crm_path"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    execution = ExecutionService(env["control_db"], supply=supply, trade=trade, crm=crm)
    workbench = WorkbenchService(env["control_db"], execution=execution)
    control = ExecutionControl(database=env["control_db"])
    return SimpleNamespace(
        supply=supply, trade=trade, crm=crm, changes=changes,
        execution=execution, workbench=workbench, control=control,
    )


def _new_run(svc, session_id: str, user_id: str = "U-2001") -> str:
    return svc.control.create_run(session_id, user_id)


def _supply_skus(svc) -> list[str]:
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = [s["sku_id"] for s in plan["suggestions"]]
    assert len(skus) >= 2
    return skus


def _stage_supply(svc, session_id, run_id, user_id="U-2001", now=NOW):
    skus = _supply_skus(svc)
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    stage = svc.changes.stage_replenishment(
        session_id, run_id, user_id, "WH-US-01", skus, plan_calc_id=plan["plan_calc_id"], now=now,
    )
    return stage, skus


def _approve(svc, stage, *, approver="A-01", actor_role="MANAGER", decision_json=None, now=NOW):
    return svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by=approver,
        actor_role=actor_role, consumer_generation=stage["consumer_generation"],
        decision_json=decision_json, now=now,
    )


def _q(db: str, sql: str, params=()):
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


# --------------------------------------------------------------- action tests
def test_supply_replenishment_partial_approval_end_to_end(m4_env):
    svc = _services(m4_env)
    run_id = _new_run(svc, "SES-M4-SUP")
    stage, skus = _stage_supply(svc, "SES-M4-SUP", run_id)
    assert stage["payload_hash"] and len(stage["payload_hash"]) == 64
    assert stage["risk_tier"] == "R2" and stage["gate_kind"] == "approver_decision"
    assert stage["run_status"] == "REQUIRES_APPROVAL"
    assert stage["consumer_generation"] == 2
    assert stage["expires_at"] == "2026-12-29T12:00:00"
    assert stage["amount_cents"] == sum(l["est_cost_cents"] for l in stage["payload"]["lines"])
    assert len(stage["payload"]["excluded_sku_ids"]) >= 0

    # Self approval is rejected even with MANAGER role.
    with pytest.raises(AppError) as exc:
        _approve(svc, stage, approver="U-2001", now=NOW)
    assert exc.value.code == ErrorCode.SELF_APPROVAL_FORBIDDEN
    # Non-MANAGER approver cannot approve.
    with pytest.raises(AppError) as exc:
        _approve(svc, stage, approver="U-1003", actor_role="ANALYST", now=NOW)
    assert exc.value.code == ErrorCode.FORBIDDEN

    approved_skus = sorted(skus)[:2]
    approved = _approve(svc, stage, decision_json={"approved_sku_ids": approved_skus}, now=NOW)
    assert approved["gate_status"] == "APPROVED" and approved["change_status"] == "APPROVED"
    assert approved["task_status"] == "READY" and approved["run_status"] == "IN_PROGRESS"
    assert approved["consumer_generation"] == 3
    assert approved["apply_expires_at"] == "2026-12-28T12:15:00"
    gate_events = _q(
        m4_env["control_db"],
        "SELECT event_type, aggregate_id, status FROM outbox_events WHERE event_type='gate.decided'",
    )
    assert any(e[1] == stage["gate_id"] and e[2] == "PENDING" for e in gate_events)

    out = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=1),
    )
    assert out["state"] == "SUCCEEDED" and out["reused"] is False
    receipt = out["receipt"]
    assert receipt["write_actions"] == ["create_purchase_order_draft", "create_shipping_order"]
    assert receipt["approved_sku_ids"] == approved_skus
    assert sorted({l["sku_id"] for po in receipt["purchase_orders"] for l in po["lines"]}) == approved_skus
    assert sorted({l["sku_id"] for so in receipt["shipping_orders"] for l in so["lines"]}) == approved_skus
    assert all(po["status"] == "DRAFT" for po in receipt["purchase_orders"])
    assert all(so["status"] == "DRAFT" for so in receipt["shipping_orders"])
    assert receipt["total_amount_cents"] == sum(
        l["line_amount_cents"] for po in receipt["purchase_orders"] for l in po["lines"]
    )
    assert len(receipt["purchase_orders"]) == len({po["supplier_id"] for po in receipt["purchase_orders"]})
    so_groups = [(so["supplier_id"], so["transport_mode"]) for so in receipt["shipping_orders"]]
    assert len(so_groups) == len(set(so_groups))

    # Idempotent replay returns same receipt without writing again.
    replay = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=2),
    )
    assert replay["state"] == "SUCCEEDED" and replay["reused"] is True
    exec_events = _q(
        m4_env["control_db"],
        "SELECT event_type, aggregate_id, status FROM outbox_events WHERE event_type='execution.succeeded'",
    )
    assert exec_events == [("execution.succeeded", stage["change_id"], "PENDING")]
    po_rows = _q(m4_env["supply_db"], "SELECT po_no FROM purchase_orders WHERE idempotency_key=%s", (stage["change_id"],))
    assert sorted(r[0] for r in po_rows) == sorted(po["po_no"] for po in receipt["purchase_orders"])

    verified = svc.execution.verify_change(stage["change_id"], now=NOW + timedelta(minutes=2))
    assert verified["verify_state"] == "OK"
    assert [c["code"] for c in verified["checks"]] == [
        "V-S01", "V-S02", "V-S03", "V-S04", "V-S05", "V-S06", "V-S07", "V-S08",
    ]
    review = svc.execution.review_execution(stage["change_id"], now=NOW + timedelta(minutes=3))
    assert review["verdict"] == "PASS"


def test_refunds_r1_buyer_confirm_and_r2_manager_approval_end_to_end(m4_env):
    svc = _services(m4_env)

    # R1 low-risk refund requires buyer confirmation (15 min), not manager approval.
    run1 = _new_run(svc, "SES-M4-RF1", ORDER_R1[1])
    order_no, user_id, items = ORDER_R1
    stage = svc.changes.stage_refund(
        "SES-M4-RF1", run1, user_id, order_no, "quality", items,
        as_of=REFUND_AS_OF, now=REFUND_NOW,
    )
    assert stage["risk_tier"] == "R1" and stage["gate_kind"] == "user_confirm"
    assert stage["expires_at"] == "2026-11-24T12:15:00"
    assert stage["amount_cents"] == 2597
    assert stage["write_actions"] == ["refund"]
    with pytest.raises(AppError) as exc:
        svc.changes.decide_gate(
            stage["gate_id"], decision="approve", decided_by="U-4002", actor_role="BUYER",
            consumer_generation=2, now=REFUND_NOW,
        )
    assert exc.value.code == ErrorCode.FORBIDDEN
    confirmed = svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by=user_id, actor_role="BUYER",
        consumer_generation=2, now=REFUND_NOW + timedelta(minutes=1),
    )
    assert confirmed["change_status"] == "APPROVED" and confirmed["consumer_generation"] == 3
    assert confirmed["apply_expires_at"] == "2026-11-24T12:16:00"
    out = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=3, now=REFUND_NOW + timedelta(minutes=2),
    )
    assert out["state"] == "SUCCEEDED"
    receipt = out["receipt"]
    assert receipt["amount_cents"] == 2597 and receipt["refund_no"].startswith("RF-")
    order_row = _q(
        m4_env["trade_db"],
        "SELECT o.snapshot_version, i.returned_qty FROM orders o JOIN order_items i ON i.order_id=o.id "
        "WHERE o.order_no=%s AND i.id=%s", (order_no, 2),
    )[0]
    assert order_row == (2, 1)
    verified = svc.execution.verify_change(stage["change_id"], now=REFUND_NOW + timedelta(minutes=3))
    assert verified["verify_state"] == "OK"
    assert [c["code"] for c in verified["checks"]] == [f"V-T0{i}" for i in range(1, 8)]
    assert svc.execution.review_execution(stage["change_id"], now=REFUND_NOW + timedelta(minutes=4))["verdict"] == "PASS"

    # R2 whole-order refund (amount 16253 > 10000) requires approver decision.
    run2 = _new_run(svc, "SES-M4-RF2", ORDER_R2[1])
    order_no2, user_id2, items2 = ORDER_R2
    stage2 = svc.changes.stage_refund(
        "SES-M4-RF2", run2, user_id2, order_no2, "quality", items2, as_of=AS_OF, now=NOW,
    )
    assert stage2["risk_tier"] == "R2" and stage2["gate_kind"] == "approver_decision"
    assert stage2["expires_at"] == "2026-12-29T12:00:00"
    approved2 = _approve(svc, stage2, approver="A-02", now=NOW + timedelta(minutes=1))
    assert approved2["change_status"] == "APPROVED"
    out2 = svc.execution.apply_change(
        stage2["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=2),
    )
    assert out2["state"] == "SUCCEEDED" and out2["receipt"]["amount_cents"] == 16253
    remaining = _q(
        m4_env["trade_db"],
        "SELECT remaining_cents FROM v_order_financials WHERE order_no=%s", (order_no2,),
    )[0][0]
    assert int(remaining) == 0
    verified2 = svc.execution.verify_change(stage2["change_id"], now=NOW + timedelta(minutes=3))
    assert verified2["verify_state"] == "OK"


def test_address_change_r1_and_crm_internal_ticket_end_to_end(m4_env):
    svc = _services(m4_env)

    # R1 address change: buyer confirms, single use, address row inserted.
    run1 = _new_run(svc, "SES-M4-ADDR", ORDER_ADDR[1])
    order_no, user_id = ORDER_ADDR
    stage = svc.changes.stage_address_change(
        "SES-M4-ADDR", run1, user_id, order_no, "SD-济南-新地址1号", as_of=AS_OF, now=NOW,
    )
    assert stage["risk_tier"] == "R1" and stage["gate_kind"] == "user_confirm"
    assert stage["amount_cents"] is None
    assert stage["write_actions"] == ["address_change"]
    confirmed = svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by=user_id, actor_role="BUYER",
        consumer_generation=2, now=NOW + timedelta(minutes=1),
    )
    assert confirmed["change_status"] == "APPROVED"
    out = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=2),
    )
    assert out["state"] == "SUCCEEDED"
    receipt = out["receipt"]
    assert receipt["action"] == "address_change" and receipt["change_no"].startswith("AC-")
    assert receipt["new_address_json"]["city"] == "济南"
    row = _q(
        m4_env["trade_db"],
        "SELECT o.address_changed_count, o.snapshot_version, a.city, a.detail "
        "FROM orders o JOIN addresses a ON a.id=o.address_id WHERE o.order_no=%s", (order_no,),
    )[0]
    assert row == (1, 2, "济南", "新地址1号")
    verified = svc.execution.verify_change(stage["change_id"], now=NOW + timedelta(minutes=3))
    assert verified["verify_state"] == "OK"
    assert [c["code"] for c in verified["checks"]] == [f"V-T0{i}" for i in range(1, 8)]

    # Second address change on the same order must not even stage.
    with pytest.raises(AppError) as exc:
        svc.changes.stage_address_change(
            "SES-M4-ADDR", run1, user_id, order_no, "SD-济南-新地址2号", as_of=AS_OF, now=NOW + timedelta(minutes=4),
        )
    assert exc.value.code == ErrorCode.SECOND_CHANGE_FORBIDDEN

    # CRM internal ticket: R2 approver, internalOnly, no external notification.
    run2 = _new_run(svc, "SES-M4-TKT", ORDER_TICKET[1])
    order_no2, user_id2 = ORDER_TICKET
    stage2 = svc.changes.stage_internal_ticket(
        "SES-M4-TKT", run2, user_id2, order_no2, "核实退款进度", "内部核查，不通知客户",
    )
    assert stage2["risk_tier"] == "R2" and stage2["gate_kind"] == "approver_decision"
    assert stage2["amount_cents"] is None
    assert stage2["payload"]["internal_only"] is True
    assert stage2["write_actions"] == ["create_internal_ticket"]
    approved2 = _approve(svc, stage2, now=NOW + timedelta(minutes=1))
    assert approved2["change_status"] == "APPROVED"
    out2 = svc.execution.apply_change(
        stage2["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=2),
    )
    assert out2["state"] == "SUCCEEDED"
    receipt2 = out2["receipt"]
    assert receipt2["internal_only"] is True and receipt2["customer_notified"] is False
    assert receipt2["notifications_sent"] == [] and receipt2["ticket_no"].startswith("CT-")
    assert len(svc.crm.list_tickets()) == 1
    verified2 = svc.execution.verify_change(stage2["change_id"], now=NOW + timedelta(minutes=3))
    assert verified2["verify_state"] == "OK"
    assert [c["code"] for c in verified2["checks"]] == [f"V-C0{i}" for i in range(1, 6)]


# ----------------------------------------------------------- gate security
def test_gate_generation_expiry_scope_reject_first_wins(m4_env):
    svc = _services(m4_env)
    run_id = _new_run(svc, "SES-M4-GATE")
    stage, skus = _stage_supply(svc, "SES-M4-GATE", run_id)

    with pytest.raises(AppError) as exc:
        svc.changes.decide_gate(
            stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
            consumer_generation=1, now=NOW,
        )
    assert exc.value.code == ErrorCode.GENERATION_MISMATCH

    for bad in (
        {"approved_sku_ids": []},
        {"approved_sku_ids": ["SKU-9999"]},
        {"approved_sku_ids": [skus[0], skus[0]]},
        {"other": [skus[0]]},
    ):
        with pytest.raises(AppError) as exc:
            _approve(svc, stage, decision_json=bad, now=NOW)
        assert exc.value.code == ErrorCode.INVALID_APPROVAL_SCOPE

    # 24h approval gate expiry (isolate gate window from v5 demand validity, which expires earlier)
    _q(
        m4_env["control_db"],
        "UPDATE changes SET demand_valid_until=%s WHERE change_id=%s",
        (NOW + timedelta(days=2), stage["change_id"]),
    )
    expired_decision_at = NOW + timedelta(days=1, seconds=1)
    with pytest.raises(AppError) as exc:
        _approve(svc, stage, now=expired_decision_at)
    assert exc.value.code == ErrorCode.GATE_EXPIRED
    gate_row = _q(m4_env["control_db"], "SELECT status, decided_via, decided_by FROM gates WHERE gate_id=%s", (stage["gate_id"],))[0]
    assert gate_row == ("EXPIRED", "timeout_job", None)
    change_row = _q(m4_env["control_db"], "SELECT status FROM changes WHERE change_id=%s", (stage["change_id"],))[0]
    assert change_row[0] == "EXPIRED"
    run_row = _q(m4_env["control_db"], "SELECT status, active, error_code FROM runs WHERE run_id=%s", (run_id,))[0]
    assert run_row == ("EXPIRED", 0, "GATE_EXPIRED")

    # Rejection + first-wins + run resumes; rejected change can never apply.
    run2 = _new_run(svc, "SES-M4-REJ")
    stage2, _ = _stage_supply(svc, "SES-M4-REJ", run2)
    with pytest.raises(AppError) as exc:
        svc.changes.decide_gate(
            stage2["gate_id"], decision="reject", decided_by="A-01", actor_role="MANAGER",
            consumer_generation=2, decision_json={"approved_sku_ids": [skus[0]]}, now=NOW,
        )
    assert exc.value.code == ErrorCode.INVALID_APPROVAL_SCOPE
    rejected = svc.changes.decide_gate(
        stage2["gate_id"], decision="reject", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=2, now=NOW + timedelta(minutes=1),
    )
    assert rejected["change_status"] == "REJECTED" and rejected["task_status"] == "BLOCKED"
    assert rejected["blocked_reason"] == "GATE_REJECTED" and rejected["run_status"] == "IN_PROGRESS"
    assert rejected["consumer_generation"] == 3
    again = svc.changes.decide_gate(
        stage2["gate_id"], decision="reject", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=2, now=NOW + timedelta(minutes=2),
    )
    assert again["reused"] is True and again["change_status"] == "REJECTED"
    with pytest.raises(AppError) as exc:
        svc.changes.decide_gate(
            stage2["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
            consumer_generation=2, now=NOW + timedelta(minutes=2),
        )
    assert exc.value.code == ErrorCode.GATE_CONFLICT
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(stage2["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=2))
    assert exc.value.code == ErrorCode.CHANGE_NOT_APPLYABLE

    # Approved change apply window (15 min) expires.
    run3 = _new_run(svc, "SES-M4-WIN")
    stage3, _ = _stage_supply(svc, "SES-M4-WIN", run3)
    _approve(svc, stage3, now=NOW)
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage3["change_id"], actor_role="X01", consumer_generation=3,
            now=NOW + timedelta(minutes=16),
        )
    assert exc.value.code == ErrorCode.APPROVAL_APPLY_EXPIRED
    ch3 = _q(m4_env["control_db"], "SELECT status FROM changes WHERE change_id=%s", (stage3["change_id"],))[0]
    task3 = _q(m4_env["control_db"], "SELECT status, blocked_reason FROM tasks WHERE change_id=%s", (stage3["change_id"],))[0]
    assert ch3[0] == "EXPIRED" and task3 == ("BLOCKED", "APPLY_EXPIRED")

    # R1 user_confirm 15 min expiry
    run4 = _new_run(svc, "SES-M4-EXP15", ORDER_ADDR[1])
    stage4 = svc.changes.stage_address_change(
        "SES-M4-EXP15", run4, ORDER_ADDR[1], ORDER_ADDR[0], "SD-济南-新地址1号",
        as_of=AS_OF, now=NOW,
    )
    with pytest.raises(AppError) as exc:
        svc.changes.decide_gate(
            stage4["gate_id"], decision="approve", decided_by=ORDER_ADDR[1], actor_role="BUYER",
            consumer_generation=2, now=NOW + timedelta(minutes=16),
        )
    assert exc.value.code == ErrorCode.GATE_EXPIRED


# ------------------------------------------------------ unknown / pause / resend
def test_unknown_receipt_query_write_pause_and_single_resend(m4_env):
    svc = _services(m4_env)

    # timeout AFTER domain accept: only receipt query resolves UNKNOWN -> SUCCEEDED.
    run1 = _new_run(svc, "SES-M4-UNK1")
    stage1, _ = _stage_supply(svc, "SES-M4-UNK1", run1)
    _approve(svc, stage1, now=NOW)
    out1 = svc.execution.apply_change(
        stage1["change_id"], actor_role="X01", consumer_generation=3,
        now=NOW + timedelta(minutes=1), fault="timeout_after_accept",
    )
    assert out1["state"] == "UNKNOWN" and out1["receipt"] is None
    assert out1["handoff_ticket_no"] and out1["handoff_ticket_no"].startswith("HT-")
    ticket = _q(
        m4_env["control_db"],
        "SELECT reason, status FROM handoff_tickets WHERE ticket_no=%s", (out1["handoff_ticket_no"],),
    )[0]
    assert ticket == ("unknown_execution", "OPEN")
    assert _q(m4_env["supply_db"], "SELECT COUNT(*) FROM purchase_orders WHERE idempotency_key=%s", (stage1["change_id"],))[0][0] >= 1

    # DB guard: UNKNOWN -> FAILED is forbidden.
    conn = connect_root(m4_env["control_db"])
    try:
        with conn.cursor() as cur:
            with pytest.raises(pymysql.err.OperationalError):
                cur.execute("UPDATE executions SET state='FAILED' WHERE change_id=%s", (stage1["change_id"],))
    finally:
        conn.close()

    resolved = svc.execution.poll_receipt(stage1["change_id"], allow_resend=False, now=NOW + timedelta(minutes=2))
    assert resolved["state"] == "SUCCEEDED" and resolved["resolved_from_unknown"] is True
    assert resolved["resend_count"] == 0 and resolved["attempts"] == 1
    assert svc.execution.verify_change(stage1["change_id"], now=NOW + timedelta(minutes=2))["verify_state"] == "OK"

    # timeout BEFORE domain accept: pause allows receipt query only; resume resends once.
    run2 = _new_run(svc, "SES-M4-UNK2")
    stage2, _ = _stage_supply(svc, "SES-M4-UNK2", run2)
    _approve(svc, stage2, now=NOW)
    out2 = svc.execution.apply_change(
        stage2["change_id"], actor_role="X01", consumer_generation=3,
        now=NOW + timedelta(minutes=1), fault="timeout_before_accept",
    )
    assert out2["state"] == "UNKNOWN"
    assert svc.supply.get_replenishment_receipt(stage2["change_id"]) is None
    paused_poll = svc.execution.poll_receipt(
        stage2["change_id"], allow_resend=True, now=NOW + timedelta(minutes=2), write_paused=True,
    )
    assert paused_poll["state"] == "UNKNOWN" and paused_poll["resend_count"] == 0
    assert svc.supply.get_replenishment_receipt(stage2["change_id"]) is None
    resent = svc.execution.resolve_unknown(
        stage2["change_id"], allow_resend=True, now=NOW + timedelta(minutes=3), write_paused=False,
    )
    assert resent["state"] == "SUCCEEDED" and resent["resend_count"] == 1 and resent["attempts"] == 2
    assert svc.execution.verify_change(stage2["change_id"], now=NOW + timedelta(minutes=4))["verify_state"] == "OK"
    again = svc.execution.resolve_unknown(stage2["change_id"], allow_resend=True, now=NOW + timedelta(minutes=5))
    assert again["state"] == "SUCCEEDED" and again["reused"] is True

    # New writes are blocked while write pause flag is on.
    run3 = _new_run(svc, "SES-M4-PAUSE")
    stage3, _ = _stage_supply(svc, "SES-M4-PAUSE", run3)
    _approve(svc, stage3, now=NOW)
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage3["change_id"], actor_role="X01", consumer_generation=3,
            now=NOW + timedelta(minutes=4), write_paused=True,
        )
    assert exc.value.code == ErrorCode.WRITE_PAUSED
    assert _q(m4_env["control_db"], "SELECT COUNT(*) FROM executions WHERE change_id=%s", (stage3["change_id"],))[0][0] == 0
    # Receipt query/verify/reconcile remain available while paused.
    assert svc.execution.poll_receipt(stage1["change_id"], now=NOW + timedelta(minutes=4))["state"] == "SUCCEEDED"
    assert svc.execution.reconcile(now=NOW + timedelta(minutes=4))["ok"] is True


# ------------------------------------------- fencing and definite rejection
def test_consumer_generation_fencing_and_definite_failure_no_write(m4_env):
    svc = _services(m4_env)
    run_id = _new_run(svc, "SES-M4-FENCE")
    stage, _ = _stage_supply(svc, "SES-M4-FENCE", run_id)
    _approve(svc, stage, now=NOW)

    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(stage["change_id"], actor_role="A01", consumer_generation=3, now=NOW)
    assert exc.value.code == ErrorCode.ROLE_VIOLATION
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(stage["change_id"], actor_role="X01", consumer_generation=2, now=NOW)
    assert exc.value.code == ErrorCode.CONSUMER_FENCED
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage["change_id"], actor_role="X01", consumer_generation=3, idempotency_key="wrong-key", now=NOW,
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    assert _q(m4_env["control_db"], "SELECT COUNT(*) FROM executions WHERE change_id=%s", (stage["change_id"],))[0][0] == 0
    ok = svc.execution.apply_change(stage["change_id"], actor_role="X01", consumer_generation=3, now=NOW)
    assert ok["state"] == "SUCCEEDED"

    # Definite business rejection after approve: domain revalidation fails, no refund row,
    # execution/change/task all FAILED (never retried automatically).
    run2 = _new_run(svc, "SES-M4-FAIL", ORDER_R2[1])
    order_no, user_id, items = ORDER_R2
    stage2 = svc.changes.stage_refund(
        "SES-M4-FAIL", run2, user_id, order_no, "quality", items, as_of=AS_OF, now=NOW,
    )
    _approve(svc, stage2, approver="A-02", now=NOW)
    conn = connect_root(m4_env["trade_db"])
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE order_items SET returned_qty=qty WHERE id=31")
    finally:
        conn.close()
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage2["change_id"], actor_role="X01", consumer_generation=3, now=NOW + timedelta(minutes=1),
        )
    assert exc.value.code in {ErrorCode.SNAPSHOT_CHANGED, ErrorCode.APPROVAL_MISMATCH, ErrorCode.ALREADY_REFUNDED}
    rows = _q(
        m4_env["control_db"],
        "SELECT e.state, e.error_code, c.status, t.status FROM executions e "
        "JOIN changes c ON c.change_id=e.change_id JOIN tasks t ON t.change_id=c.change_id "
        "WHERE e.change_id=%s", (stage2["change_id"],),
    )[0]
    assert rows[0] == "FAILED" and rows[1] is not None and rows[2] == "FAILED" and rows[3] == "FAILED"
    assert _q(m4_env["trade_db"], "SELECT COUNT(*) FROM refunds WHERE idempotency_key=%s", (stage2["change_id"],))[0][0] == 0
    with pytest.raises(AppError) as exc:
        svc.execution.verify_change(stage2["change_id"], now=NOW + timedelta(minutes=2))
    assert exc.value.code == ErrorCode.VERIFY_NOT_READY


# ------------------------------------------ startup recovery + reconcile + workbench
def test_recovery_reconcile_mismatch_orphan_and_workbench_snapshot(m4_env):
    svc = _services(m4_env)
    session_id = "SES-M4-REC"
    run_id = _new_run(svc, session_id)
    stage, skus = _stage_supply(svc, session_id, run_id)
    approved_skus = sorted(skus)[:2]
    _approve(svc, stage, decision_json={"approved_sku_ids": approved_skus}, now=NOW)
    out = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=3,
        now=NOW + timedelta(minutes=1), fault="timeout_after_accept",
    )
    assert out["state"] == "UNKNOWN"

    # Simulate a crashed process leaving an agent_run + delegation + running attempt.
    ar_id = svc.control.start_agent_run(run_id, "A01")
    svc.control.open_delegation(
        run_id=run_id, from_agent_run_id=ar_id, to_role="A03",
        task_type="analyze_supply", domain="supply", brief={"warehouse_id": "WH-US-01"},
    )
    recovered = svc.execution.recover_on_startup(now=NOW + timedelta(minutes=2))
    assert recovered["agent_runs_timed_out"] == 1
    assert recovered["delegations_failed"] == 1
    assert recovered["attempts_failed"] >= 1
    assert recovered["executions_checked"] == 1
    assert recovered["resolved"] == [stage["change_id"]]
    assert recovered["unknown"] == [] and recovered["resent"] == 0
    assert _q(m4_env["control_db"], "SELECT status, error_code FROM agent_runs WHERE agent_run_id=%s", (ar_id,))[0] == ("TIMEOUT", "PROCESS_RESTART")
    assert svc.execution.verify_change(stage["change_id"], now=NOW + timedelta(minutes=3))["verify_state"] == "OK"

    snap = svc.workbench.snapshot(limit=20)
    assert any(s["session_id"] == session_id for s in snap["sessions"])
    assert any(g["change_id"] == stage["change_id"] and g["status"] == "APPROVED" for g in snap["approvals"])
    rec = next(r for r in snap["receipts"] if r["change_id"] == stage["change_id"])
    assert rec["state"] == "SUCCEEDED" and rec["verify_state"] == "OK"
    assert set(rec["write_actions"]) == {"create_purchase_order_draft", "create_shipping_order"}
    assert any(v["change_id"] == stage["change_id"] and v["verify_state"] == "OK" for v in snap["verifications"])
    kinds = {e["kind"] for e in snap["trajectory"]}
    for expected in ("change.staged", "gate.created", "gate.decided", "execution.started",
                     "execution.unknown", "execution.succeeded", "verify.completed"):
        assert expected in kinds
    assert snap["reconcile"]["ok"] is True
    assert snap["reconcile"]["duplicates"] == 0
    assert snap["reconcile"]["amount_mismatches"] == 0
    assert snap["reconcile"]["orphans"] == 0

    # Corrupt control receipt amount -> reconcile detects amount mismatch.
    conn = connect_root(m4_env["control_db"])
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE executions SET receipt_json=JSON_SET(receipt_json, '$.total_amount_cents', 1) "
                "WHERE change_id=%s", (stage["change_id"],),
            )
    finally:
        conn.close()
    # Domain receipt written without control execution -> orphan detected.
    change = svc.changes.get_change(stage["change_id"])
    approved = change["status_history"]["decision_json"]["approved_sku_ids"]
    effective = {
        **change["payload"],
        "approved_sku_ids": approved,
        "lines": [l for l in change["payload"]["lines"] if l["sku_id"] in set(approved)],
    }
    effective["total_cost_cents"] = sum(l["est_cost_cents"] for l in effective["lines"])
    svc.supply.execute_replenishment(
        "ORPHAN-SUP-0001", effective, operator="X01", now=NOW + timedelta(minutes=4),
    )
    bad = svc.execution.reconcile(now=NOW + timedelta(minutes=5))
    assert bad["amount_mismatches"] == 1
    assert bad["orphans"] == 1
    assert bad["ok"] is False
    assert any(m["type"] == "orphan_supply" for m in bad["mismatches"])


# ---------------------------------------------------- tool handlers + invariants
def test_x01_execution_handlers_and_default_gateway_read_only(m4_env):
    svc = _services(m4_env)
    default_handlers = build_default_handlers()
    assert "stage_replenishment" not in default_handlers
    assert "apply_change" not in default_handlers
    handlers = build_execution_handlers(changes=svc.changes, execution=svc.execution)
    assert set(handlers) == {
        "stage_replenishment", "stage_refund_change", "stage_address_change",
        "stage_internal_ticket", "apply_change", "verify_change", "get_change_status",
    }
    run_id = _new_run(svc, "SES-M4-TOOL")
    full_plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = [s["sku_id"] for s in full_plan["suggestions"]][:2]
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    ctx = ToolContext(
        role_code="X01", user_id="U-2001", run_id=run_id, session_id="SES-M4-TOOL",
        scope_warehouses=("WH-US-01",), as_of=AS_OF,
    )
    staged = handlers["stage_replenishment"](ctx, {
        "warehouse_id": "WH-US-01", "sku_ids": skus, "plan_calc_id": plan["plan_calc_id"],
    })
    change = staged.result
    assert change["status"] == "PENDING_GATE"
    _approve(svc, change, approver="A-01", now=NOW)
    applied = handlers["apply_change"](ctx, {
        "change_id": change["change_id"], "idempotency_key": change["change_id"],
    })
    assert applied.result["state"] == "SUCCEEDED"
    verified = handlers["verify_change"](ctx, {"change_id": change["change_id"]})
    assert verified.result["verify_state"] == "OK"
    status = handlers["get_change_status"](ctx, {"change_id": change["change_id"]})
    assert status.result["status"] == "APPLIED" and status.result["verify_state"] == "OK"
    assert status.result["write_actions"] == ["create_purchase_order_draft", "create_shipping_order"]
    with pytest.raises(AppError) as exc:
        handlers["stage_replenishment"](
            ToolContext(role_code="X01", user_id="U-2001", run_id=run_id, scope_warehouses=("WH-US-01",)),
            {"warehouse_id": "WH-US-01", "sku_ids": skus},
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT