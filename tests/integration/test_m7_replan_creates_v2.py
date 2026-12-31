# -*- coding: utf-8 -*-
"""M7-T2 integration: at most one evidence-gap replan, new plan_version, old results archived."""
from __future__ import annotations

import json

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"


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


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def test_evidence_gap_triggers_one_replan_with_new_plan_version_and_archives_old_results(m3_db):
    req = AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="ZZZZZZZZ", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="ZZZZZZZZ",
    )
    res = _engine(m3_db).run(req)
    assert res.status == "COMPLETED" and res.verdict == "PASS", (res.status, res.error_code, res.summary)
    assert res.plan_version == 2

    plans = _rows(m3_db, "SELECT plan_version, reason, dag_json FROM analysis_plans WHERE analysis_id=%s ORDER BY plan_version", (res.analysis_id,))
    assert [p["plan_version"] for p in plans] == [1, 2]
    assert plans[0]["reason"] == "deterministic_scene_dag"
    assert plans[1]["reason"] == "evidence_gap_replan"
    assert _json(plans[1]["dag_json"])["plan_version"] == 2

    artifacts = _rows(m3_db, "SELECT plan_version, kind, payload_json FROM agent_artifacts WHERE analysis_id=%s ORDER BY plan_version, artifact_id", (res.analysis_id,))
    v1_bundle = [a for a in artifacts if a["plan_version"] == 1 and a["kind"] == "EVIDENCE_BUNDLE"]
    v2_bundle = [a for a in artifacts if a["plan_version"] == 2 and a["kind"] == "EVIDENCE_BUNDLE"]
    assert len(v1_bundle) == 1 and _json(v1_bundle[0]["payload_json"])["gaps"] == ["KNOWLEDGE_NO_HIT"]
    assert len(v2_bundle) == 1 and _json(v2_bundle[0]["payload_json"])["gaps"] == []
    report_artifacts = [a for a in artifacts if a["kind"] == "ANALYSIS_REPORT"]
    assert report_artifacts and all(a["plan_version"] == 2 for a in report_artifacts)
    report_payload = _json(report_artifacts[0]["payload_json"])
    assert report_payload["title"].endswith("知识问答报告")
    assert report_payload["summary"].startswith("知识库命中")
    assert "当前没有需要补货的 SKU" not in report_payload["summary"]
    assert report_payload["metrics"] == [] and report_payload["findings"] == []
    fact_claims = _rows(
        m3_db,
        "SELECT claim_text FROM report_claims WHERE report_id=%s AND claim_type='FACT' ORDER BY seq",
        (res.report_id,),
    )
    assert fact_claims and fact_claims[0]["claim_text"] == report_payload["facts"][0]
    review_artifacts = [a for a in artifacts if a["kind"] == "REVIEW_VERDICT"]
    assert review_artifacts and all(a["plan_version"] == 2 for a in review_artifacts)

    msgs = _rows(m3_db, "SELECT plan_version, message_type, from_role, to_role FROM agent_messages WHERE analysis_id=%s ORDER BY seq", (res.analysis_id,))
    types = {(m["plan_version"], m["message_type"]) for m in msgs}
    assert (2, "replan_request") in types and (2, "replan_plan") in types
    assert any(m["plan_version"] == 1 and m["message_type"] == "evidence_ready" for m in msgs)

    task = _rows(m3_db, "SELECT status, plan_version, report_id, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "COMPLETED" and task["plan_version"] == 2 and task["report_id"] == res.report_id
    budget = _json(task["budget_json"])
    assert budget["replans_used"] == 1

    nodes = _rows(m3_db, "SELECT plan_version, agent_role, status FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,))
    by_plan = {}
    for n in nodes:
        by_plan.setdefault(n["plan_version"], {})[n["agent_role"]] = n["status"]
    assert by_plan[1]["evidence"] == "COMPLETED"
    assert by_plan[1]["synthesis"] == "PENDING" and by_plan[1]["review"] == "PENDING"
    assert by_plan[2]["evidence"] == "COMPLETED" and by_plan[2]["synthesis"] == "COMPLETED" and by_plan[2]["review"] == "COMPLETED"


def test_second_gap_returns_blocked_and_never_creates_plan_3(m3_db, monkeypatch):
    from app.knowledge import KnowledgeService

    monkeypatch.setattr(KnowledgeService, "agentic_retrieve", lambda self, *a, **kw: {"hits": [], "count": 0})
    req = AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="ZZZZZZZZ", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="ZZZZZZZZ",
    )
    res = _engine(m3_db).run(req)
    assert res.status == "BLOCKED"
    assert res.error_code == "EVIDENCE_INSUFFICIENT"
    plans = _rows(m3_db, "SELECT plan_version FROM analysis_plans WHERE analysis_id=%s ORDER BY plan_version", (res.analysis_id,))
    assert [p["plan_version"] for p in plans] == [1, 2]
    task = _rows(m3_db, "SELECT status, plan_version, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "BLOCKED" and task["plan_version"] == 2
    assert _json(task["budget_json"])["replans_used"] == 1
    assert _rows(m3_db, "SELECT * FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,)) == []