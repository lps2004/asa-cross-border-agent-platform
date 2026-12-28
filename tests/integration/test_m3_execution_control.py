# -*- coding: utf-8 -*-
"""M3 integration: execution-domain control plane (runs/agent_runs/delegations) and single-writer."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.agents.execution import ExecutionControl
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.tools.gateway import ToolGateway
from app.tools.models import ToolContext, ToolOutput
from app.tools.registry import ToolRegistry
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"


def _query(db: str, sql: str, params=()):
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def test_run_lifecycle_allows_only_one_active_run_per_session(m3_control):
    control = ExecutionControl(database=m3_control)
    session_id = "SES-M3-001"
    run1 = control.create_run(session_id, "U-2001")
    assert run1.startswith("RUN-") and len(run1) <= 24
    row = _query(m3_control, "SELECT status, active, ended_at FROM runs WHERE run_id=%s", (run1,))[0]
    assert row == ("IN_PROGRESS", 1, None)

    with pytest.raises(AppError) as exc:
        control.create_run(session_id, "U-2001")
    assert exc.value.code == ErrorCode.RUN_ALREADY_ACTIVE

    with pytest.raises(AppError) as exc:
        control.finish_run(run1, status="RUNNING")
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    control.finish_run(run1, status="COMPLETED")
    row = _query(m3_control, "SELECT status, active, ended_at FROM runs WHERE run_id=%s", (run1,))[0]
    assert row[0] == "COMPLETED" and row[1] == 0 and row[2] is not None
    run2 = control.create_run(session_id, "U-2001")
    assert run2 != run1
    control.finish_run(run2, status="CANCELLED", error_code="USER_CANCEL")


def test_agent_run_single_running_limit_eight_and_completed_output(m3_control):
    control = ExecutionControl(database=m3_control)
    run_id = control.create_run("SES-M3-002", "U-2001")
    with pytest.raises(AppError) as exc:
        control.start_agent_run(run_id, "Z99")
    assert exc.value.code == ErrorCode.ROLE_VIOLATION

    ar1 = control.start_agent_run(run_id, "A01")
    with pytest.raises(AppError) as exc:
        control.start_agent_run(run_id, "A03")
    assert exc.value.code == ErrorCode.AGENT_RUN_ACTIVE
    with pytest.raises(AppError) as exc:
        control.finish_agent_run(ar1, status="COMPLETED")
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    control.finish_agent_run(
        ar1, status="COMPLETED", output={"ok": True}, model_calls=1, tool_calls=2, tokens=10, elapsed_ms=5,
    )
    row = _query(m3_control, "SELECT status, model_calls, tool_calls, tokens, output_json, ended_at FROM agent_runs WHERE agent_run_id=%s", (ar1,))[0]
    assert row[0] == "COMPLETED" and row[1] == 1 and row[2] == 2 and row[3] == 10
    assert json.loads(row[4]) == {"ok": True} and row[5] is not None

    # ar1 already counted; create 7 more (total 8), then the 9th must hit AGENT_RUN_LIMIT.
    roles = ["A03", "E01", "X01", "A08", "A03", "E01", "A01"]
    for idx, role in enumerate(roles, start=2):
        arid = control.start_agent_run(run_id, role)
        control.finish_agent_run(arid, status="FAILED", error_code="TEST_FAIL")
    with pytest.raises(AppError) as exc:
        control.start_agent_run(run_id, "A03")
    assert exc.value.code == ErrorCode.AGENT_RUN_LIMIT


def test_delegation_roles_routes_digest_and_limit(m3_control):
    control = ExecutionControl(database=m3_control)
    run_id = control.create_run("SES-M3-003", "U-2001")
    coord = control.start_agent_run(run_id, "A01")

    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run_id, from_agent_run_id=coord, to_role="A04", task_type="analyze_supply", domain="supply",
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run_id, from_agent_run_id=coord, to_role="A03", task_type="execute_change", domain="supply",
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run_id, from_agent_run_id=coord, to_role="A03", task_type="analyze_supply", domain="aftersales",
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    d1 = control.open_delegation(
        run_id=run_id, from_agent_run_id=coord, to_role="A03", task_type="analyze_supply",
        domain="supply", brief={"warehouse_id": "WH-US-01"},
    )
    with pytest.raises(AppError) as exc:
        control.complete_delegation(d1, {"ok": True})
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    control.accept_delegation(d1)
    control.complete_delegation(d1, {"result": "done"})
    row = _query(
        m3_control,
        "SELECT status, to_role, task_type, domain, depth, brief_digest, result_json, result_digest, accepted_at, ended_at "
        "FROM delegations WHERE delegation_id=%s",
        (d1,),
    )[0]
    assert row[0] == "COMPLETED" and row[1] == "supply_specialist"
    assert row[2] == "analyze_supply" and row[3] == "supply" and row[4] == 1
    assert len(row[5]) == 64 and len(row[7]) == 64
    assert json.loads(row[6]) == {"result": "done"}
    assert row[8] is not None and row[9] is not None

    # alias role accepted, executor routes allowed for supply/aftersales, PENDING can reject
    d2 = control.open_delegation(
        run_id=run_id, from_agent_run_id=coord, to_role="aftersales_specialist",
        task_type="analyze_aftersales", domain="aftersales", brief={"order_no": "SO-1"},
    )
    control.reject_delegation(d2, error_code="OUT_OF_SCOPE")
    row2 = _query(m3_control, "SELECT status, accepted_at, ended_at, error_code FROM delegations WHERE delegation_id=%s", (d2,))[0]
    assert row2[0] == "REJECTED" and row2[1] is None and row2[2] is not None and row2[3] == "OUT_OF_SCOPE"
    with pytest.raises(AppError) as exc:
        control.accept_delegation(d2)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    control.open_delegation(
        run_id=run_id, from_agent_run_id=coord, to_role="X01", task_type="execute_change",
        domain="supply", brief={"change": "stage"},
    )
    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run_id, from_agent_run_id=coord, to_role="X01", task_type="execute_change",
            domain="aftersales", brief={"change": "stage2"},
        )
    assert exc.value.code == ErrorCode.DELEGATION_LIMIT
    assert len(_query(m3_control, "SELECT delegation_id FROM delegations WHERE run_id=%s", (run_id,))) == 3


def test_only_coordinator_may_delegate_and_run_must_match(m3_control):
    control = ExecutionControl(database=m3_control)
    run1 = control.create_run("SES-M3-004", "U-2001")
    coord = control.start_agent_run(run1, "A01")
    run2 = control.create_run("SES-M3-005", "U-2001")
    specialist = control.start_agent_run(run2, "A03")
    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run2, from_agent_run_id=specialist, to_role="A03", task_type="analyze_supply",
            domain="supply", brief={},
        )
    assert exc.value.code == ErrorCode.ROLE_VIOLATION
    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run2, from_agent_run_id=coord, to_role="A03", task_type="analyze_supply",
            domain="supply", brief={},
        )
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND
    # a finished coordinator can no longer delegate
    control.finish_agent_run(coord, status="FAILED", error_code="TEST")
    with pytest.raises(AppError) as exc:
        control.open_delegation(
            run_id=run1, from_agent_run_id=coord, to_role="A03", task_type="analyze_supply",
            domain="supply", brief={},
        )
    assert exc.value.code == ErrorCode.ROLE_VIOLATION


def _tool_ctx(role: str, trace: str) -> ToolContext:
    return ToolContext(
        role_code=role, tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        run_id="RUN-M3", trace_id=trace, scope_warehouses=("WH-US-01",), scope_customers=(),
        as_of=AS_OF, budget=RunBudget(), metadata={},
    )


def test_write_tool_is_x01_only_single_writer_via_tool_gateway(m3_db):
    registry = ToolRegistry(database=m3_db)
    calls = []

    def fake_stage(ctx, args):
        calls.append((ctx.role_code, args))
        return ToolOutput(result={"staged": True, "warehouse_id": args["warehouse_id"]}, citations=())

    gateway = ToolGateway(registry, {"stage_replenishment": fake_stage}, audit_database=m3_db)
    trace_a = uuid4().hex
    with pytest.raises(AppError) as exc:
        gateway.invoke(
            _tool_ctx("A03", trace_a), "stage_replenishment",
            {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
        )
    assert exc.value.code == ErrorCode.TOOL_NOT_ALLOWED
    assert calls == []
    audit = _query(
        m3_db, "SELECT action, role_code FROM audit_log WHERE trace_id=%s", (trace_a,),
    )
    assert audit == [("role_violation", "A03")]

    trace_x = uuid4().hex
    output = gateway.invoke(
        _tool_ctx("X01", trace_x), "stage_replenishment",
        {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
    )
    assert output.result == {"staged": True, "warehouse_id": "WH-US-01"}
    assert calls == [("X01", {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]})]

    # orchestrator/A07/reviewer/evidence/replenishment are all denied write tools
    for role in ("A01", "A02", "A07", "A08", "E01"):
        with pytest.raises(AppError) as exc:
            gateway.invoke(
                _tool_ctx(role, uuid4().hex), "stage_replenishment",
                {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
            )
        assert exc.value.code == ErrorCode.TOOL_NOT_ALLOWED