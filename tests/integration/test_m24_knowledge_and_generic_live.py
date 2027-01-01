# -*- coding: utf-8 -*-
"""M24 Task 3 integration: live KNOWLEDGE answer and generic structured interpretation."""
from __future__ import annotations

import json

import httpx

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from tests.integration._m24_fakes import (
    a02_query_plan_payload,
    domain_insight_payload,
    domain_role_from_system,
)

AS_OF = "2026-12-28T12:00:00+08:00"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _report_row(db: str, analysis_id: str):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.payload_json, t.budget_json, t.status "
                "FROM analysis_tasks t JOIN agent_artifacts a "
                "ON a.analysis_id = t.analysis_id AND a.kind='ANALYSIS_REPORT' "
                "WHERE t.analysis_id=%s "
                "ORDER BY a.plan_version DESC, a.artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            row = cur.fetchone()
            budget = _json(row["budget_json"])
            return _json(row["payload_json"]), budget, row["status"], budget.get("error_code")
    finally:
        conn.close()


def _request(**overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="退货政策有哪些要求？", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="退货政策",
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _gateway(a07_builder):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        role = domain_role_from_system(system)
        if role:
            calls.append(f"{role.lower()}_domain_insight")
            content = domain_insight_payload(ctx, role)
        elif "A02" in system:
            calls.append("a02_query_plan")
            content = a02_query_plan_payload(ctx)
        elif "A07" in system:
            calls.append("a07_synthesis")
            content = a07_builder(ctx)
        elif "A08" in system:
            calls.append("a08_review")
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40, "total_tokens": 120},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    return gateway, calls


def test_live_knowledge_answer_has_grounded_interpretation_and_used_citations(m3_db):
    def a07(ctx):
        base = str(ctx.get("base_summary") or "")[:1200]
        citations = list(ctx.get("citations") or [])
        ref = citations[0]
        return {
            "headline": "退货政策知识库回答",
            "summary": base,
            "key_points": [{"text": base[:300], "evidence_refs": [ref]}],
            "decision_cards": [],
            "caveats": ["仅基于当前有效知识库片段，不包含外部实时政策。"],
            "answer": base,
            "used_citations": [ref],
        }

    gateway, calls = _gateway(a07)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == ["a02_query_plan", "a07_synthesis", "a08_review"]
    report, budget, status, _ = _report_row(m3_db, res.analysis_id)
    interpretation = report.get("interpretation")
    assert isinstance(interpretation, dict)
    assert interpretation["schema_version"] == 1
    assert interpretation["scene"] == "KNOWLEDGE"
    assert interpretation["model"]["mode"] == "live"
    assert interpretation["answer"]
    assert interpretation["used_citations"]
    assert set(interpretation["used_citations"]) <= set(report["citations"])
    assert report["summary"] == interpretation["summary"]
    assert budget["effective_mode"] == "live"
    assert [c["purpose"] for c in budget["model_calls"]] == [
        "a02_query_plan", "a07_synthesis", "a08_review",
    ]
    assert budget["model_usage"]["live_calls"] == 3


def test_live_generic_replenishment_returns_interpretation(m3_db):
    def a07(ctx):
        base = str(ctx.get("base_summary") or "")[:1200]
        citations = list(ctx.get("citations") or [])
        ref = citations[0]
        return {
            "headline": "补货分析解读（只读）",
            "summary": base,
            "key_points": [{"text": base[:300], "evidence_refs": [ref]}],
            "recommendations": [{
                "text": "请由业务人员核对建议后再决定是否进入人工审批。",
                "evidence_refs": [ref],
            }],
            "decision_cards": [],
            "caveats": ["仅基于当前快照，不自动执行任何写操作。"],
        }

    gateway, calls = _gateway(a07)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request(
        scene="REPLENISHMENT", question="帮我看看补货建议", knowledge_query=None,
    ))
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == [
        "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]
    report, budget, _, _ = _report_row(m3_db, res.analysis_id)
    interpretation = report.get("interpretation")
    assert interpretation["schema_version"] == 1
    assert interpretation["scene"] == "REPLENISHMENT"
    assert interpretation["headline"] == "补货分析解读（只读）"
    assert interpretation["key_points"]
    assert interpretation["recommendations"]
    assert report["summary"] == interpretation["summary"]
    assert budget["model_usage"]["live_calls"] == 4


def test_live_generic_ungrounded_summary_degrades_to_rule_without_fake_interpretation(m3_db):
    def a07(ctx):
        return {
            "headline": "补货分析解读",
            "summary": "WH-US-01 共 999 个 SKU 建议补货，预计成本 999999 分。",
            "key_points": [{
                "text": "共 999 个 SKU 建议补货。",
                "evidence_refs": [list(ctx.get("citations") or [])[0]],
            }],
            "decision_cards": [],
            "caveats": ["仅基于当前快照。"],
        }

    gateway, _ = _gateway(a07)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request(
        scene="REPLENISHMENT", question="帮我看看补货建议", knowledge_query=None,
    ))
    assert res.status == "DEGRADED", res.error_code
    assert res.degraded is True
    assert res.effective_mode == "rule"
    assert res.error_code == "INTERPRETATION_UNGROUNDED"
    assert res.degraded_reason == "INTERPRETATION_UNGROUNDED"
    report, budget, _, _ = _report_row(m3_db, res.analysis_id)
    assert "interpretation" not in report
    assert "999999" not in report["summary"]
    assert report["summary"].startswith("WH-US-01")
    a07_call = next(c for c in budget["model_calls"] if c["purpose"] == "a07_synthesis")
    assert a07_call["degraded"] is True
    assert a07_call["degraded_reason"] == "INTERPRETATION_UNGROUNDED"
    assert budget["effective_mode"] == "rule"
    assert budget["model_usage"]["degraded_calls"] == 1
