# -*- coding: utf-8 -*-
"""M6 integration: A04/A05/A06 single-domain and JOINT analyses persist typed artifacts."""
from __future__ import annotations

import json
from collections import Counter

from app.agents.engine import AnalysisEngine, AnalysisRequest, combine_review_verdict, evaluate_hard_checks
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"
DOMAIN_ROLES = ("replenishment", "fulfillment", "voc", "contribution", "synthesis", "review")


def _request(**overrides) -> AnalysisRequest:
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="请分析 WH-US-01 的经营情况", warehouse_id="WH-US-01", as_of=AS_OF,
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


def _artifact_payload(db: str, artifact_id: str) -> dict:
    rows = _rows(db, "SELECT payload_json FROM agent_artifacts WHERE artifact_id=%s", (artifact_id,))
    value = rows[0]["payload_json"]
    return json.loads(value) if isinstance(value, str) else value


def _report(db: str, res) -> dict:
    return _artifact_payload(db, next(a["artifact_id"] for a in res.artifacts if a["kind"] == "ANALYSIS_REPORT"))


def test_fulfillment_scene_completed_persists_typed_artifacts_and_no_write(m3_db):
    res = _engine(m3_db).run(_request(scene="FULFILLMENT", question="分析履约风险"))
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    assert res.nodes == {
        "coordinator": "COMPLETED", "evidence": "COMPLETED", "replenishment": "SKIPPED",
        "fulfillment": "COMPLETED", "voc": "SKIPPED", "contribution": "SKIPPED",
        "synthesis": "COMPLETED", "review": "COMPLETED",
    }
    assert Counter(a["kind"] for a in res.artifacts) == {
        "EVIDENCE_BUNDLE": 1, "PROPOSAL_BRIEF": 1, "ANALYSIS_REPORT": 1, "REVIEW_VERDICT": 1,
    }
    assert "履约风险订单 1 单" in res.summary
    report = _report(m3_db, res)
    assert report["findings"] == []
    assert {m["metric_key"]: m["value"] for m in report["metrics"]}["fulfillment_risk_orders"] == "1"
    assert "snapshot:SNP-000001:fulfillment" in report["citations"]
    tasks = _rows(m3_db, "SELECT status, report_id FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))
    assert tasks[0]["status"] == "COMPLETED" and tasks[0]["report_id"] == res.report_id
    plans = _rows(m3_db, "SELECT dag_json FROM analysis_plans WHERE analysis_id=%s", (res.analysis_id,))
    dag_json = plans[0]["dag_json"]
    dag = json.loads(dag_json) if isinstance(dag_json, str) else dag_json
    assert dag["scene"] == "FULFILLMENT"
    nodes = _rows(m3_db, "SELECT agent_role, status FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,))
    assert dict((r["agent_role"], r["status"]) for r in nodes)["fulfillment"] == "COMPLETED"
    audit = _rows(m3_db, "SELECT action, target FROM audit_log WHERE trace_id=%s", (res.analysis_id,))
    assert audit and all(r["action"] == "tool_invoke" for r in audit)
    assert {r["target"] for r in audit}.isdisjoint({"stage_replenishment", "stage_refund_change", "apply_change"})


def test_voc_scene_routes_from_question_and_reports_blocked_domain_gracefully(m3_db):
    res = _engine(m3_db).run(_request(question="计算本月 VOC 投诉率"))
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    assert res.nodes["voc"] == "COMPLETED" and res.nodes["fulfillment"] == "SKIPPED"
    assert "12.00%" in res.summary
    report = _report(m3_db, res)
    metrics = {m["metric_key"]: m["value"] for m in report["metrics"]}
    assert metrics["voc_complaint_rate"] == "12.00"
    assert metrics["voc_complaint_orders"] == "12"
    assert metrics["voc_signed_orders"] == "100"


def test_contribution_scene_completed_and_discloses_refund_recalculation(m3_db):
    res = _engine(m3_db).run(_request(scene="CONTRIBUTION", question="经营贡献分析"))
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    assert res.nodes["contribution"] == "COMPLETED"
    assert "19.23 USD" in res.summary and "4.33 USD" in res.summary
    report = _report(m3_db, res)
    metrics = {m["metric_key"]: m["value"] for m in report["metrics"]}
    assert metrics["contribution_margin"] == "19.23"
    assert metrics["contribution_after_refund"] == "4.33"


def test_joint_scene_merges_four_domains_and_persists_all_artifacts(m3_db):
    res = _engine(m3_db).run(_request(scene="JOINT", question="联合分析：补货、履约、VOC、贡献"))
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    assert res.nodes == {
        "coordinator": "COMPLETED", "evidence": "COMPLETED", "replenishment": "COMPLETED",
        "fulfillment": "COMPLETED", "voc": "COMPLETED", "contribution": "COMPLETED",
        "synthesis": "COMPLETED", "review": "COMPLETED",
    }
    kinds = Counter(a["kind"] for a in res.artifacts)
    assert kinds == {
        "EVIDENCE_BUNDLE": 1, "PROPOSAL_BRIEF": 5, "ANALYSIS_REPORT": 1, "REVIEW_VERDICT": 1,
    }
    report = _report(m3_db, res)
    keys = {m["metric_key"] for m in report["metrics"]}
    assert {"fulfillment_risk_orders", "voc_complaint_rate", "contribution_margin"} <= keys
    assert "snapshot:SNP-000001:fulfillment" in report["citations"]
    assert "snapshot:SNP-000001:voc" in report["citations"]
    assert "snapshot:SNP-000001:contribution" in report["citations"]
    assert report["facts"] and report["hypotheses"] and report["limitations"]
    assert "联合分析完成" in res.summary and "12.00%" in res.summary
    claims = _rows(m3_db, "SELECT claim_type, evidence_ids_json FROM report_claims WHERE report_id=%s",
                   (res.report_id,))
    assert any(c["claim_type"] == "FACT" for c in claims)
    evidence_refs = _rows(m3_db, "SELECT COUNT(*) AS n FROM evidence_refs WHERE analysis_id=%s",
                          (res.analysis_id,))
    assert evidence_refs[0]["n"] >= 4
    nodes = _rows(m3_db, "SELECT agent_role, status FROM task_nodes WHERE analysis_id=%s",
                  (res.analysis_id,))
    statuses = {r["agent_role"]: r["status"] for r in nodes}
    for role in DOMAIN_ROLES:
        assert statuses[role] == "COMPLETED"


def test_a08_hard_failure_is_never_overridden_by_model_pass(m3_db):
    res = _engine(m3_db).run(_request(scene="VOC", question="VOC 投诉率"))
    report = _report(m3_db, res)
    bad = dict(report, citations=["citation:not-in-evidence"])
    bundle = _artifact_payload(m3_db, next(a["artifact_id"] for a in res.artifacts if a["kind"] == "EVIDENCE_BUNDLE"))
    proposal = _artifact_payload(m3_db, next(a["artifact_id"] for a in res.artifacts if a["kind"] == "PROPOSAL_BRIEF"))
    hard = evaluate_hard_checks(bad, bundle, proposal)
    assert hard["ok"] is False
    verdict, issues = combine_review_verdict(hard, "PASS", [])
    assert verdict == "INSUFFICIENT"
    assert any(i["code"] == "CITATION_UNGROUNDED" for i in issues)