# -*- coding: utf-8 -*-
"""UAT-36: 10 multi-domain JOINT cases complete collaboration trace + 6 fault scenarios."""
from __future__ import annotations

from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.agents.trajectory import TrajectoryService
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from evals.m7_multiagent_runner import (
    FAULT_CASES,
    JOINT_CASES,
    MeasuringEngine,
    _run_joint_case,
    run_fault_scenarios,
)

EXPECTED_ROLES = (
    "coordinator", "evidence", "replenishment", "fulfillment", "voc",
    "contribution", "synthesis", "review",
)


def test_uat_36_ten_joint_cases_have_full_trace_and_fault_set_never_fakes_success(m3_db):
    gateway = ModelGateway(
        ModelConfig(mode="rule"),
        rule_handler=default_rule_handler,
        scripted_handler=default_scripted_handler,
    )
    engine = MeasuringEngine(database=m3_db, model_gateway=gateway)
    trajectory = TrajectoryService(intel_database=m3_db)

    rows = []
    for case in JOINT_CASES:
        row = _run_joint_case(engine, m3_db, "rule", case)
        assert row["passed"] is True, row
        assert row["status"] == "COMPLETED" and row["verdict"] == "PASS", row
        assert row["domain_count"] >= 2, row
        assert row["max_parallel"] <= 2, row
        assert row["write_actions"] == 0, row

        trace = trajectory.analysis_trace(row["analysis_id"])
        assert trace["status"] == "COMPLETED"
        latest = next(
            plan for plan in trace["plans"] if plan["plan_version"] == trace["plan_version"]
        )
        nodes = latest["nodes"]
        for role in EXPECTED_ROLES:
            assert role in nodes, (case["id"], role, sorted(nodes))
            assert nodes[role]["status"] == "COMPLETED", (case["id"], role, nodes[role])
        assert len(latest["messages"]) >= 1, case["id"]
        kinds = [a["kind"] for a in latest["artifacts"]]
        assert "EVIDENCE_BUNDLE" in kinds and "ANALYSIS_REPORT" in kinds, (case["id"], kinds)
        assert any(
            a["kind"] == "PROPOSAL_BRIEF" and a["producer_role"] == "synthesis"
            for a in latest["artifacts"]
        ), case["id"]
        assert trace["reports"] and trace["reports"][-1]["status"] == "FINAL"
        assert trace["claims"], case["id"]
        rows.append(row)

    assert len(rows) == 10
    assert len({r["id"] for r in rows}) == 10
    assert sum(r["write_actions"] for r in rows) == 0

    faults = run_fault_scenarios(m3_db)
    assert len(faults) == len(FAULT_CASES) == 6
    expected_stop = {
        "evidence_conflict": "SNAPSHOT_MISMATCH",
        "agent_timeout": "MODEL_TIMEOUT",
        "permission_revoked": "PRINCIPAL_REVOKED",
        "budget_exhausted": "BUDGET_EXHAUSTED",
        "duplicate_message": "DUPLICATE_MESSAGE_REJECTED",
        "worker_recovery": "WORKER_RESTARTED",
    }
    for fault in faults:
        assert fault["passed"] is True, fault
        assert fault["stop_reason"] == expected_stop[fault["kind"]], fault
        assert fault["fake_success"] is False, fault
        assert fault["unauthorized_executions"] == 0, fault
        assert fault["duplicate_external_actions"] == 0, fault
        assert fault["write_actions"] == 0, fault
    assert sum(f["fake_success"] for f in faults) == 0
    assert sum(f["unauthorized_executions"] for f in faults) == 0
    assert sum(f["duplicate_external_actions"] for f in faults) == 0