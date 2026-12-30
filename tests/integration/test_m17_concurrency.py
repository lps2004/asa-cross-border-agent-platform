# -*- coding: utf-8 -*-
"""M17 real concurrency tests against MySQL test databases.

Each race uses a threading.Barrier and per-thread service instances / DB
connections. Assertions focus on externally observable side effects: a single
active run, a single gate decision, a single external write and a single audit
row for the winning alert claim.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta

import pymysql
import pytest

from app.agents.execution import ExecutionControl
from app.decisions.alerts import AlertService
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.service import ExecutionService
from app.quality.invariants import check_invariants
from scripts import _env
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService

AS_OF = "2026-12-28T12:00:00+08:00"
NOW = datetime(2026, 12, 28, 12, 0)


def _exec_sql(database: str, sql: str, params=()):
    kw = _env.mysql_root_config()
    kw["database"] = database
    conn = pymysql.connect(autocommit=True, cursorclass=pymysql.cursors.DictCursor, **kw)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall()) if cur.description else cur.rowcount
    finally:
        conn.close()


def _race(calls):
    barrier = threading.Barrier(len(calls))
    results: list[object] = [None] * len(calls)
    errors: list[BaseException | None] = [None] * len(calls)

    def worker(idx, fn):
        try:
            barrier.wait(timeout=15)
            results[idx] = fn()
        except BaseException as exc:  # noqa: BLE001 - captured and asserted by caller
            errors[idx] = exc

    threads = [threading.Thread(target=worker, args=(i, fn)) for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "concurrent worker did not finish"
    return results, errors


def _changes(env) -> ChangeService:
    return ChangeService(
        env["control_db"],
        supply=SupplyService(database=env["supply_db"]),
        trade=TradeService(database=env["trade_db"]),
    )


def _execution(env) -> ExecutionService:
    return ExecutionService(
        env["control_db"],
        supply=SupplyService(database=env["supply_db"]),
        trade=TradeService(database=env["trade_db"]),
        crm=CrmTicketService(env["crm_path"]),
    )


def _stage_supply(env, *, session_id: str, run_id: str) -> dict:
    svc = _changes(env)
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = [s["sku_id"] for s in plan["suggestions"]]
    assert len(skus) >= 2
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    return svc.stage_replenishment(
        session_id, run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], now=NOW,
    )


def _approve_stage(env, stage: dict, approver: str = "A-01") -> dict:
    return _changes(env).decide_gate(
        stage["gate_id"], decision="approve", decided_by=approver,
        actor_role="MANAGER", consumer_generation=stage["consumer_generation"], now=NOW,
    )


def test_concurrent_create_run_allows_single_active_run(m4_env):
    session_id = "SES-M17-RACE-RUN"

    def call():
        return ExecutionControl(database=m4_env["control_db"]).create_run(session_id, "U-2001")

    results, errors = _race([call, call])
    assert sum(r is not None for r in results) == 1
    assert sum(
        isinstance(e, AppError) and e.code == ErrorCode.RUN_ALREADY_ACTIVE for e in errors
    ) == 1
    rows = _exec_sql(
        m4_env["control_db"],
        "SELECT run_id, active FROM runs WHERE session_id=%s",
        (session_id,),
    )
    assert len(rows) == 1 and int(rows[0]["active"]) == 1


def test_concurrent_decide_gate_has_one_decision_event(m4_env):
    session_id = "SES-M17-RACE-GATE"
    run_id = ExecutionControl(database=m4_env["control_db"]).create_run(session_id, "U-2001")
    stage = _stage_supply(m4_env, session_id=session_id, run_id=run_id)

    def decide(approver: str):
        return lambda: _changes(m4_env).decide_gate(
            stage["gate_id"], decision="approve", decided_by=approver,
            actor_role="MANAGER", consumer_generation=stage["consumer_generation"], now=NOW,
        )

    results, errors = _race([decide("A-01"), decide("A-02")])
    assert sum(r is not None for r in results) == 1
    assert sum(
        isinstance(e, AppError) and e.code in {ErrorCode.GATE_CONFLICT, ErrorCode.CHANGE_NOT_APPLYABLE}
        for e in errors
    ) == 1
    gate = _exec_sql(
        m4_env["control_db"],
        "SELECT status, decided_by FROM gates WHERE gate_id=%s",
        (stage["gate_id"],),
    )[0]
    assert gate["status"] == "APPROVED"
    assert gate["decided_by"] in {"A-01", "A-02"}
    change = _exec_sql(
        m4_env["control_db"],
        "SELECT status, decided_by FROM changes WHERE change_id=%s",
        (stage["change_id"],),
    )[0]
    assert change["status"] == "APPROVED"
    assert change["decided_by"] == gate["decided_by"]
    events = _exec_sql(
        m4_env["control_db"],
        "SELECT COUNT(*) AS c FROM events WHERE run_id=%s AND kind='gate.decided'",
        (run_id,),
    )[0]["c"]
    assert int(events) == 1
    tasks = _exec_sql(
        m4_env["control_db"],
        "SELECT status FROM tasks WHERE change_id=%s",
        (stage["change_id"],),
    )
    assert tasks == [{"status": "READY"}]
    assert check_invariants(env="test").ok


def test_concurrent_apply_change_writes_external_domain_once(m4_env):
    session_id = "SES-M17-RACE-APPLY"
    run_id = ExecutionControl(database=m4_env["control_db"]).create_run(session_id, "U-2001")
    stage = _stage_supply(m4_env, session_id=session_id, run_id=run_id)
    _approve_stage(m4_env, stage)
    generation = int(stage["consumer_generation"]) + 1
    apply_now = NOW + timedelta(minutes=1)

    def apply():
        return _execution(m4_env).apply_change(
            stage["change_id"], actor_role="X01",
            consumer_generation=generation, now=apply_now,
        )

    results, errors = _race([apply, apply])
    fresh = [
        r for r in results
        if r and r.get("state") == "SUCCEEDED" and r.get("reused") is False
        and r.get("resolved_from_unknown") is False
    ]
    reused = [r for r in results if r and r.get("reused") is True]
    assert not [r for r in results if r and r.get("state") == "UNKNOWN"], results
    assert len(fresh) == 1, results
    assert len(reused) <= 1, results
    for exc in errors:
        if exc is not None:
            assert isinstance(exc, AppError)
            assert exc.code in {ErrorCode.CHANGE_NOT_APPLYABLE, ErrorCode.CONSUMER_FENCED}

    change_id = stage["change_id"]
    executions = _exec_sql(
        m4_env["control_db"],
        "SELECT execution_id, state, verify_state FROM executions WHERE change_id=%s",
        (change_id,),
    )
    assert len(executions) == 1 and executions[0]["state"] == "SUCCEEDED"
    attempts = _exec_sql(
        m4_env["control_db"],
        "SELECT COUNT(*) AS c FROM attempts WHERE task_id=(SELECT task_id FROM tasks WHERE change_id=%s)",
        (change_id,),
    )[0]["c"]
    assert int(attempts) == 1
    started = _exec_sql(
        m4_env["control_db"],
        "SELECT COUNT(*) AS c FROM events WHERE run_id=%s AND kind='execution.started'",
        (run_id,),
    )[0]["c"]
    assert int(started) == 1
    supply_receipts = _exec_sql(
        m4_env["supply_db"],
        "SELECT COUNT(*) AS c FROM replenish_executions WHERE change_id=%s",
        (change_id,),
    )[0]["c"]
    assert int(supply_receipts) == 1
    pos = _exec_sql(
        m4_env["supply_db"],
        "SELECT COUNT(*) AS c FROM purchase_orders WHERE idempotency_key=%s",
        (change_id,),
    )[0]["c"]
    assert int(pos) == len(fresh[0]["receipt"]["purchase_orders"])
    assert int(pos) >= 1
    po_nos = {
        row["po_no"]
        for row in _exec_sql(
            m4_env["supply_db"],
            "SELECT po_no FROM purchase_orders WHERE idempotency_key=%s",
            (change_id,),
        )
    }
    assert po_nos == {po["po_no"] for po in fresh[0]["receipt"]["purchase_orders"]}
    change = _exec_sql(
        m4_env["control_db"],
        "SELECT status FROM changes WHERE change_id=%s",
        (change_id,),
    )[0]["status"]
    assert change == "APPLIED"
    assert check_invariants(env="test").ok


@pytest.fixture
def intel_test(topology):
    return topology["intel"]["test_name"]


def _make_alert(topology, suffix: str) -> tuple[AlertService, str]:
    svc = AlertService(database=topology["intel"]["test_name"])
    # Audit rows are append-only in asa_intel_test, so use a unique object id per
    # run to keep the per-alert audit assertion isolated from historical rows.
    object_id = f"PRP-M17-{suffix}-{uuid.uuid4().hex[:10]}"
    row, created = svc.raise_alert(
        tenant_id="TNT-000001", env_id="ENV-000001", scene="m17_race",
        object_type="proposal", object_id=object_id, window_key="W-M17",
        rule_version="v1", actor="system",
    )
    assert created is True
    return svc, row["alert_id"]


def _audit_count(intel_db: str, alert_id: str, action: str) -> int:
    return int(_exec_sql(
        intel_db,
        "SELECT COUNT(*) AS c FROM audit_log WHERE target=%s AND action=%s",
        (alert_id, action),
    )[0]["c"])


def test_concurrent_alert_claim_different_users_single_winner(topology, intel_test):
    _, alert_id = _make_alert(topology, "CLAIM-DIFF")
    try:
        def claim(user_id: str):
            return lambda: AlertService(database=intel_test).claim(
                alert_id, tenant_id="TNT-000001", env_id="ENV-000001", claimed_by=user_id,
            )

        results, errors = _race([claim("U-1001"), claim("U-2001")])
        winners = [r for r in results if r and r.get("status") == "CLAIMED"]
        assert len(winners) == 1
        assert sum(
            isinstance(e, AppError) and e.code == ErrorCode.FORBIDDEN for e in errors
        ) == 1
        row = _exec_sql(intel_test, "SELECT * FROM alerts WHERE alert_id=%s", (alert_id,))[0]
        assert row["status"] == "CLAIMED" and row["claimed_by"] == winners[0]["claimed_by"]
        assert row["claimed_at"] is not None
        assert _audit_count(intel_test, alert_id, "alert_claim") == 1
    finally:
        _exec_sql(intel_test, "DELETE FROM alerts WHERE alert_id=%s", (alert_id,))
    assert check_invariants(env="test").ok


def test_concurrent_alert_claim_same_user_is_idempotent(topology, intel_test):
    _, alert_id = _make_alert(topology, "CLAIM-SAME")
    try:
        def claim():
            return AlertService(database=intel_test).claim(
                alert_id, tenant_id="TNT-000001", env_id="ENV-000001", claimed_by="U-1001",
            )

        results, errors = _race([claim, claim])
        assert all(e is None for e in errors)
        assert len(results) == 2
        assert all(r["status"] == "CLAIMED" and r["claimed_by"] == "U-1001" for r in results)
        assert _audit_count(intel_test, alert_id, "alert_claim") == 1
    finally:
        _exec_sql(intel_test, "DELETE FROM alerts WHERE alert_id=%s", (alert_id,))
    assert check_invariants(env="test").ok


def test_concurrent_alert_close_vs_claim_is_atomic(topology, intel_test):
    _, alert_id = _make_alert(topology, "CLOSE-CLAIM")
    try:
        def close():
            return AlertService(database=intel_test).close(
                alert_id, tenant_id="TNT-000001", env_id="ENV-000001", actor="U-2001",
            )

        def claim():
            return AlertService(database=intel_test).claim(
                alert_id, tenant_id="TNT-000001", env_id="ENV-000001", claimed_by="U-1001",
            )

        results, errors = _race([close, claim])
        closed_rows = [r for r in results if r and r.get("status") == "CLOSED"]
        assert len(closed_rows) == 1
        claim_result = results[1] if results else None
        claim_error = errors[1]
        if claim_result is not None:
            assert claim_result["status"] == "CLAIMED"
        else:
            assert isinstance(claim_error, AppError)
            assert claim_error.code == ErrorCode.INVALID_ARGUMENT
        row = _exec_sql(intel_test, "SELECT * FROM alerts WHERE alert_id=%s", (alert_id,))[0]
        assert row["status"] == "CLOSED" and row["closed_at"] is not None
        if row["claimed_by"] is not None:
            assert row["claimed_by"] == "U-1001" and row["claimed_at"] is not None
        assert _audit_count(intel_test, alert_id, "alert_close") == 1
        assert _audit_count(intel_test, alert_id, "alert_claim") == (
            1 if claim_result is not None else 0
        )
    finally:
        _exec_sql(intel_test, "DELETE FROM alerts WHERE alert_id=%s", (alert_id,))
    assert check_invariants(env="test").ok