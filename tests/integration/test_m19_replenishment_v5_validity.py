# -*- coding: utf-8 -*-
"""M19 integration: v5 demand validity, timeout expiry, drift supersede and replan diff."""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.agents.execution import ExecutionControl
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.replan import build_replan_diff
from app.execution.service import ExecutionService
from app.execution.workbench import WorkbenchService
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"
NOW = datetime(2026, 12, 31, 10, 0, 0)


def _services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    execution = ExecutionService(env["control_db"], supply=supply, trade=trade, crm=None)
    workbench = WorkbenchService(env["control_db"], execution=execution)
    control = ExecutionControl(database=env["control_db"])
    return SimpleNamespace(
        supply=supply, trade=trade, changes=changes, execution=execution,
        workbench=workbench, control=control,
    )


def _stage(svc, session_id: str, *, now=NOW):
    run_id = svc.control.create_run(session_id, "U-2001")
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = [s["sku_id"] for s in plan["suggestions"]]
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    stage = svc.changes.stage_replenishment(
        session_id, run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], as_of=AS_OF, now=now,
    )
    return stage


def _approve(svc, stage, *, now):
    return svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=stage["consumer_generation"], now=now,
    )


def _q(db: str, sql: str, params=()):
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _insert_new_snapshot(env) -> None:
    conn = connect_root(env["supply_db"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(snapshot_version), 0) + 1 AS v FROM inventory_snapshots")
            version = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO inventory_snapshots (snapshot_version, as_of, snapshot_hash, created_at) "
                "VALUES (%s, %s, %s, NOW(3))",
                (version, "2026-12-28 12:00:00", "f" * 64),
            )
    finally:
        conn.close()


def test_stage_persists_v5_demand_valid_until_and_payload_metadata(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-STAGE")
    payload = stage["payload"]
    valid_until = datetime.fromisoformat(stage["demand_valid_until"])
    ttl = int(payload["proposal_ttl_minutes"])
    assert ttl in {240, 60}
    assert payload["validity_reason"] == ("URGENT" if ttl == 60 else "STANDARD")
    assert valid_until == NOW + timedelta(minutes=ttl)
    assert payload["demand_valid_until"] == stage["demand_valid_until"]
    assert payload["plan_input_as_of"] == AS_OF
    row = _q(
        m4_env["control_db"],
        "SELECT demand_valid_until, supersedes_change_id FROM changes WHERE change_id=%s",
        (stage["change_id"],),
    )[0]
    assert row[0] == valid_until and row[1] is None


def test_approve_before_deadline_then_apply_after_demand_expiry_returns_plan_expired(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-APPLY-EXPIRED")
    valid_until = datetime.fromisoformat(stage["demand_valid_until"])
    decided = _approve(svc, stage, now=valid_until - timedelta(seconds=1))
    assert decided["gate_status"] == "APPROVED" and decided["change_status"] == "APPROVED"
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage["change_id"], actor_role="X01", consumer_generation=3,
            idempotency_key=stage["change_id"], now=valid_until + timedelta(seconds=1),
        )
    assert exc.value.code == ErrorCode.PLAN_EXPIRED
    change = svc.changes.get_change(stage["change_id"])
    assert change["status"] == "EXPIRED"
    assert change["status_history"]["blocked_reason"] == "PROPOSAL_EXPIRED"
    assert _q(m4_env["supply_db"], "SELECT COUNT(*) FROM purchase_orders")[0][0] == 0


def test_pending_approval_after_demand_expiry_returns_plan_expired_and_expires_ledger(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-PENDING-EXPIRED")
    valid_until = datetime.fromisoformat(stage["demand_valid_until"])
    with pytest.raises(AppError) as exc:
        _approve(svc, stage, now=valid_until)  # boundary is inclusive expiry
    assert exc.value.code == ErrorCode.PLAN_EXPIRED
    row = _q(
        m4_env["control_db"],
        "SELECT c.status, g.status, g.decided_via, t.status, t.blocked_reason, r.status, r.error_code "
        "FROM changes c JOIN gates g ON g.change_id=c.change_id JOIN tasks t ON t.change_id=c.change_id "
        "JOIN runs r ON r.run_id=c.run_id WHERE c.change_id=%s",
        (stage["change_id"],),
    )[0]
    assert row == ("EXPIRED", "EXPIRED", "timeout_job", "BLOCKED", "PROPOSAL_EXPIRED", "EXPIRED", "PROPOSAL_EXPIRED")
    assert any(
        e[0] == "change.expired" and "PROPOSAL_EXPIRED" in str(e[1])
        for e in _q(m4_env["control_db"], "SELECT kind, payload_json FROM events WHERE run_id=%s", (stage["run_id"],))
    )


def test_apply_window_expired_earlier_than_demand_window_keeps_approval_apply_expired(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-APPLY-WINDOW")
    valid_until = datetime.fromisoformat(stage["demand_valid_until"])
    decided = _approve(svc, stage, now=NOW + timedelta(minutes=1))
    apply_expires = datetime.fromisoformat(decided["apply_expires_at"])
    assert apply_expires < valid_until
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage["change_id"], actor_role="X01", consumer_generation=3,
            idempotency_key=stage["change_id"], now=valid_until + timedelta(seconds=1),
        )
    assert exc.value.code == ErrorCode.APPROVAL_APPLY_EXPIRED


def test_snapshot_change_before_approval_supersedes_gate_and_requires_replan(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-SNAP-APPROVE")
    _insert_new_snapshot(m4_env)
    with pytest.raises(AppError) as exc:
        _approve(svc, stage, now=NOW + timedelta(minutes=1))
    assert exc.value.code == ErrorCode.REPLAN_REQUIRED
    row = _q(
        m4_env["control_db"],
        "SELECT c.status, g.status, g.decided_via, t.status, t.blocked_reason, r.status, r.error_code "
        "FROM changes c JOIN gates g ON g.change_id=c.change_id JOIN tasks t ON t.change_id=c.change_id "
        "JOIN runs r ON r.run_id=c.run_id WHERE c.change_id=%s",
        (stage["change_id"],),
    )[0]
    assert row == ("EXPIRED", "EXPIRED", "timeout_job", "BLOCKED", "REPLAN_REQUIRED", "EXPIRED", "REPLAN_REQUIRED")


def test_snapshot_change_before_apply_returns_replan_required_without_side_effects(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-SNAP-APPLY")
    _approve(svc, stage, now=NOW + timedelta(minutes=1))
    _insert_new_snapshot(m4_env)
    with pytest.raises(AppError) as exc:
        svc.execution.apply_change(
            stage["change_id"], actor_role="X01", consumer_generation=3,
            idempotency_key=stage["change_id"], now=NOW + timedelta(minutes=2),
        )
    assert exc.value.code == ErrorCode.REPLAN_REQUIRED
    change = svc.changes.get_change(stage["change_id"])
    assert change["status"] == "EXPIRED"
    assert change["status_history"]["blocked_reason"] == "REPLAN_REQUIRED"
    assert _q(m4_env["control_db"], "SELECT COUNT(*) FROM executions WHERE change_id=%s", (stage["change_id"],))[0][0] == 0
    assert _q(m4_env["supply_db"], "SELECT COUNT(*) FROM purchase_orders")[0][0] == 0
    assert _q(m4_env["supply_db"], "SELECT COUNT(*) FROM shipping_orders")[0][0] == 0


def test_approvals_read_model_exposes_validity_and_executable_filter(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-READ")
    valid_until = datetime.fromisoformat(stage["demand_valid_until"])
    items = svc.workbench.approvals(user_id="U-2001", now=NOW + timedelta(minutes=1))
    item = next(x for x in items if x["change_id"] == stage["change_id"])
    assert item["demand_valid_until"] == stage["demand_valid_until"]
    assert item["effective_deadline"] == stage["demand_valid_until"]
    assert item["validity_state"] == "VALID" and item["expired_reason"] is None
    assert item["replan_available"] is False

    expired_items = svc.workbench.approvals(user_id="U-2001", now=valid_until + timedelta(seconds=1))
    expired = next(x for x in expired_items if x["change_id"] == stage["change_id"])
    assert expired["validity_state"] == "EXPIRED"
    assert expired["expired_reason"] == "PROPOSAL_EXPIRED"
    assert expired["replan_available"] is True

    _approve(svc, stage, now=NOW + timedelta(minutes=1))
    assert svc.workbench.approvals(
        user_id="U-2001", executable_only=True, now=valid_until + timedelta(seconds=1),
    ) == []
    executable = svc.workbench.approvals(
        user_id="U-2001", executable_only=True, now=NOW + timedelta(minutes=2),
    )
    assert any(x["change_id"] == stage["change_id"] for x in executable)


def test_replan_diff_compares_frozen_stage_payload_with_current_v5_workbench(m4_env):
    svc = _services(m4_env)
    stage = _stage(svc, "SES-M19-DIFF")
    change = svc.changes.get_change(stage["change_id"])
    current = svc.supply.replenishment_workbench("WH-US-01", as_of=AS_OF)
    diff = build_replan_diff(change, current, now=NOW + timedelta(minutes=1))
    assert diff["compare_change_id"] == stage["change_id"]
    assert diff["old"]["plan_calc_id"] == change["payload"]["plan_calc_id"]
    assert diff["current"]["policy_version"] == "SP-2027-04-v5"
    assert diff["current"]["snapshot_version"] == current["snapshot_version"]
    assert isinstance(diff["changed"], bool)
    assert isinstance(diff["lines"], list) and diff["lines"]
    for line in diff["lines"]:
        assert {"sku_id", "old_qty", "new_qty", "old_transport", "new_transport", "change"} <= set(line)
        assert line["change"] in {"UNCHANGED", "CHANGED", "ADDED", "REMOVED"}
