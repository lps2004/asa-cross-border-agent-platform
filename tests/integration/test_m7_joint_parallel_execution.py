# -*- coding: utf-8 -*-
"""M7-T1 integration: JOINT domains run with real parallelism bounded at 2 and shared budget."""
from __future__ import annotations

import json
import threading
import time

from app.agents import engine as engine_mod
from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.infrastructure.budget import RunBudget
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"


def _request(**overrides) -> AnalysisRequest:
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="联合分析：补货、履约、VOC、贡献", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="JOINT",
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _engine(db: str) -> AnalysisEngine:
    gateway = ModelGateway(
        ModelConfig(mode="rule"), rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
    )
    return AnalysisEngine(database=db, model_gateway=gateway)


def _rows(db: str, sql: str, params=()):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _report_payload(db: str, res) -> dict:
    artifact_id = next(a["artifact_id"] for a in res.artifacts if a["kind"] == "ANALYSIS_REPORT")
    value = _rows(db, "SELECT payload_json FROM agent_artifacts WHERE artifact_id=%s", (artifact_id,))[0]["payload_json"]
    return json.loads(value) if isinstance(value, str) else value


def test_joint_runs_domains_in_parallel_with_at_most_two_concurrent(m3_db, monkeypatch):
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "roles": []}

    orig_rep = AnalysisEngine._run_replenishment
    orig_domain = AnalysisEngine._run_domain

    def wrapped_rep(self, *args, **kwargs):
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
            state["roles"].append("replenishment")
        try:
            time.sleep(0.08)
            return orig_rep(self, *args, **kwargs)
        finally:
            with lock:
                state["active"] -= 1

    def wrapped_domain(self, state_arg, node_id, domain, *args, **kwargs):
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
            state["roles"].append(domain)
        try:
            time.sleep(0.08)
            return orig_domain(self, state_arg, node_id, domain, *args, **kwargs)
        finally:
            with lock:
                state["active"] -= 1

    monkeypatch.setattr(AnalysisEngine, "_run_replenishment", wrapped_rep)
    monkeypatch.setattr(AnalysisEngine, "_run_domain", wrapped_domain)

    res = _engine(m3_db).run(_request())
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    assert state["max_active"] == 2
    assert sorted(state["roles"]) == ["contribution", "fulfillment", "replenishment", "voc"]
    assert all(res.nodes.get(role) == "COMPLETED" for role in (
        "coordinator", "evidence", "replenishment", "fulfillment", "voc", "contribution", "synthesis", "review",
    ))
    # artifact kinds and deterministic aggregation preserved
    kinds = [a["kind"] for a in res.artifacts]
    assert kinds.count("PROPOSAL_BRIEF") == 5
    assert kinds.count("EVIDENCE_BUNDLE") == 1 and kinds.count("ANALYSIS_REPORT") == 1
    report = _report_payload(m3_db, res)
    metric_keys = [m["metric_key"] for m in report["metrics"]]
    assert metric_keys[0] == "fulfillment_risk_orders"
    assert metric_keys.index("fulfillment_risk_orders") < metric_keys.index("voc_complaint_rate") < metric_keys.index("contribution_margin")
    # messages persisted with unique monotonic seq despite parallel inserts
    rows = _rows(m3_db, "SELECT seq FROM agent_messages WHERE analysis_id=%s ORDER BY seq", (res.analysis_id,))
    seqs = [int(r["seq"]) for r in rows]
    assert seqs == list(range(1, len(seqs) + 1))


def test_joint_budget_exhaustion_in_parallel_marks_degraded_not_completed(m3_db):
    # A02 consumes 3 tool calls; the 4th limited tool call must fail and cancel queued domains.
    budget = RunBudget(max_tool_calls=3, max_model_calls=16, timeout_s=120.0)
    res = _engine(m3_db).run(_request(budget=budget))

    assert res.status == "DEGRADED"
    assert res.error_code == "BUDGET_EXHAUSTED"
    assert res.verdict is None
    assert res.report_id is None
    snap = budget.snapshot()
    assert snap["tool_calls"] == 3
    assert snap["cancelled"] is True
    task = _rows(m3_db, "SELECT status, report_id, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "DEGRADED" and task["report_id"] is None
    payload = task["budget_json"]
    payload = json.loads(payload) if isinstance(payload, str) else payload
    assert payload["error_code"] == "BUDGET_EXHAUSTED"
    assert payload["used"]["tool_calls"] == 3
    assert _rows(m3_db, "SELECT * FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,)) == []
    nodes = {r["agent_role"]: r["status"] for r in _rows(
        m3_db, "SELECT agent_role, status FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,),
    )}
    assert "RUNNING" not in nodes.values()
    assert nodes["coordinator"] == "COMPLETED"
    assert nodes["evidence"] == "COMPLETED"