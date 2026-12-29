# -*- coding: utf-8 -*-
"""M7-T3 integration: EventLog seq/dedup/SSE resume + TrajectoryService read model."""
from __future__ import annotations

import json
import threading

import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.agents.trajectory import TrajectoryService
from app.domain.errors import AppError
from app.execution.event_log import EventLog
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"


def _truncate_events(control_db: str) -> None:
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            cur.execute("TRUNCATE TABLE events")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()


@pytest.fixture()
def clean_events(topology):
    control_db = topology["control"]["test_name"]
    _truncate_events(control_db)
    try:
        yield control_db
    finally:
        _truncate_events(control_db)


def test_event_log_monotonic_seq_idempotent_and_last_event_id_resume(clean_events):
    log = EventLog(control_database=clean_events)
    e1 = log.append(
        run_id="RUN-T3-0001", session_id="SES-T3-0001", kind="run.started",
        payload={"question": "补货", "api_key": "sk-secret", "stack": "Traceback x"},
    )
    e2 = log.append(
        run_id="RUN-T3-0001", session_id="SES-T3-0001", kind="agent.started",
        payload={"role": "evidence", "nested": {"password": "p@ss", "ok": 2}},
    )
    assert (e1["seq"], e2["seq"]) == (1, 2)
    assert e2["id"] > e1["id"]
    assert "sk-secret" not in json.dumps(e1) and "password" not in json.dumps(e2)
    assert "p@ss" not in json.dumps(e2)

    # Replay of an already written (run_id, seq) is idempotent.
    dupe = log.append(
        run_id="RUN-T3-0001", session_id="SES-T3-0001", kind="run.started",
        payload={"question": "补货"}, seq=1,
    )
    assert dupe["id"] == e1["id"] and dupe["seq"] == 1
    assert len(log.replay("RUN-T3-0001")) == 2

    frames = log.stream("RUN-T3-0001")
    assert frames[0].startswith(f"id: {e1['id']}\n")
    assert f"id: {e2['id']}\n" in frames[1]
    assert len(frames) == 2

    resumed = log.stream("RUN-T3-0001", last_event_id=str(e1["id"]))
    assert len(resumed) == 1 and resumed[0].startswith(f"id: {e2['id']}\n")

    with pytest.raises(AppError):
        log.append(run_id="RUN-T3-0001", session_id="SES-T3-0001", kind="evil.event", payload={})


def test_event_log_concurrent_appends_get_unique_monotonic_seq(clean_events):
    log = EventLog(control_database=clean_events)
    errors: list[Exception] = []

    def worker(i: int):
        try:
            for j in range(5):
                log.append(
                    run_id="RUN-T3-0002", session_id="SES-T3-0001",
                    kind="agent.completed", payload={"worker": i, "n": j},
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    events = log.replay("RUN-T3-0002")
    assert [e["seq"] for e in events] == list(range(1, 21))


def test_trajectory_partitions_by_plan_version_for_replanned_analysis(m3_db, clean_events):
    gateway = ModelGateway(
        ModelConfig(mode="rule"), rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
    )
    engine = AnalysisEngine(database=m3_db, model_gateway=gateway)
    res = engine.run(AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="ZZZZZZZZ", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="ZZZZZZZZ",
    ))
    assert res.status == "COMPLETED"

    trace = TrajectoryService(intel_database=m3_db, control_database=clean_events).analysis_trace(res.analysis_id)
    assert trace["analysis_id"] == res.analysis_id
    assert trace["plan_version"] == 2
    assert [p["plan_version"] for p in trace["plans"]] == [1, 2]
    plan1, plan2 = trace["plans"]
    assert plan1["reason"] == "deterministic_scene_dag"
    assert plan2["reason"] == "evidence_gap_replan"
    assert plan1["nodes"]["coordinator"]["status"] == "COMPLETED"
    assert plan1["nodes"]["synthesis"]["status"] == "PENDING"
    assert plan2["nodes"]["synthesis"]["status"] == "COMPLETED"
    assert plan2["nodes"]["review"]["status"] == "COMPLETED"
    assert all(m["plan_version"] == 1 for m in plan1["messages"])
    assert all(m["plan_version"] == 2 for m in plan2["messages"])
    assert any(m["message_type"] == "replan_request" for m in plan2["messages"])
    assert all(a["plan_version"] == 2 for a in plan2["artifacts"])
    assert [a["kind"] for a in plan1["artifacts"]] == ["EVIDENCE_BUNDLE"]
    assert "ANALYSIS_REPORT" in {a["kind"] for a in plan2["artifacts"]}
    assert trace["budget"]["replans_used"] == 1
    assert len(trace["reports"]) == 1 and trace["reports"][0]["plan_version"] == 2
    assert len(trace["claims"]) > 0
    assert all("plan_version" in n for p in trace["plans"] for n in p["nodes"].values())
    assert all(n["duration_ms"] is not None for n in plan2["nodes"].values() if n["started_at"])
    assert isinstance(trace["query_audits"], list)


def test_trajectory_unknown_analysis_returns_not_found():
    with pytest.raises(AppError):
        TrajectoryService(intel_database="asa_intel_test").analysis_trace("ANL-NOT-EXIST")