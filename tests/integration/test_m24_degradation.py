# -*- coding: utf-8 -*-
"""M24 Task 5 integration: A08/A07 failure degradation without fake interpretation."""
from __future__ import annotations

import json

import httpx

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from tests.integration._m24_fakes import a02_query_plan_payload

AS_OF = "2026-12-28T12:00:00+08:00"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _report(db: str, analysis_id: str):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.payload_json, t.budget_json, t.status FROM analysis_tasks t "
                "JOIN agent_artifacts a ON a.analysis_id=t.analysis_id AND a.kind='ANALYSIS_REPORT' "
                "WHERE t.analysis_id=%s ORDER BY a.plan_version DESC, a.artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            row = cur.fetchone()
            return _json(row["payload_json"]), _json(row["budget_json"]), row["status"]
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


def _valid_answer(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    ref = list(ctx.get("citations") or [])[0]
    return {
        "headline": "退货政策知识库回答",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": [ref]}],
        "decision_cards": [],
        "caveats": ["仅基于当前有效知识库片段。"],
        "answer": base,
        "used_citations": [ref],
    }


def _gateway(a07_content=None, a08_mode="ok", fail_a07_json=False):
    calls: list[str] = []
    counters = {"a07": 0, "a08": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        if "A02" in system:
            calls.append("a02_query_plan")
            content = a02_query_plan_payload(ctx)
        elif "A07" in system:
            calls.append("a07_synthesis")
            counters["a07"] += 1
            if fail_a07_json:
                return httpx.Response(200, json={
                    "model": "nvidia/test-model",
                    "choices": [{"message": {"content": "{not-json"}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                })
            content = a07_content(ctx) if a07_content else _valid_answer(ctx)
        elif "A08" in system:
            calls.append("a08_review")
            counters["a08"] += 1
            if a08_mode == "timeout":
                raise httpx.ReadTimeout("upstream timeout", request=request)
            if a08_mode == "invalid_json":
                return httpx.Response(200, json={
                    "model": "nvidia/test-model",
                    "choices": [{"message": {"content": "not json at all"}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                })
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    return gateway, calls


def test_live_a08_timeout_degrades_to_rule_review_with_explicit_reason(m3_db):
    gateway, calls = _gateway(a08_mode="timeout")
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED", res.error_code
    assert res.degraded is True
    assert res.effective_mode == "rule"
    assert res.error_code == "MODEL_TIMEOUT"
    assert res.degraded_reason == "MODEL_TIMEOUT"
    assert calls == ["a02_query_plan", "a07_synthesis", "a08_review"]
    report, budget, status = _report(m3_db, res.analysis_id)
    assert status == "DEGRADED"
    assert isinstance(report.get("interpretation"), dict)  # A07 live output was valid and grounded
    a08_call = next(c for c in budget["model_calls"] if c["purpose"] == "a08_review")
    assert a08_call["degraded"] is True
    assert a08_call["degraded_reason"] == "MODEL_TIMEOUT"
    assert budget["effective_mode"] == "rule"
    assert budget["model_usage"]["degraded_calls"] == 1


def test_live_a08_invalid_json_degrades_to_rule_review(m3_db):
    gateway, calls = _gateway(a08_mode="invalid_json")
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.error_code == "MODEL_OUTPUT_INVALID"
    assert res.effective_mode == "rule"
    report, budget, status = _report(m3_db, res.analysis_id)
    assert status == "DEGRADED"
    assert isinstance(report.get("interpretation"), dict)
    a08_call = next(c for c in budget["model_calls"] if c["purpose"] == "a08_review")
    assert a08_call["degraded"] is True
    assert a08_call["degraded_reason"] == "MODEL_OUTPUT_INVALID"


def test_live_a07_invalid_json_degrades_without_fake_interpretation(m3_db):
    gateway, calls = _gateway(fail_a07_json=True)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.degraded is True
    assert res.error_code == "MODEL_OUTPUT_INVALID"
    assert res.effective_mode == "rule"
    assert calls == ["a02_query_plan", "a07_synthesis", "a08_review"]
    report, budget, status = _report(m3_db, res.analysis_id)
    assert status == "DEGRADED"
    assert "interpretation" not in report
    assert report["summary"].startswith("知识库命中")
    a07_call = next(c for c in budget["model_calls"] if c["purpose"] == "a07_synthesis")
    assert a07_call["degraded"] is True
    assert a07_call["degraded_reason"] == "MODEL_OUTPUT_INVALID"


def test_live_write_claim_output_degrades_without_fake_interpretation(m3_db):
    def bad(ctx):
        content = _valid_answer(ctx)
        content["caveats"] = ["已退款并已提交审批。"]
        return content

    gateway, _ = _gateway(a07_content=bad)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.error_code == "INTERPRETATION_UNGROUNDED"
    report, budget, status = _report(m3_db, res.analysis_id)
    assert status == "DEGRADED"
    assert "interpretation" not in report
    assert "已提交审批" not in report["summary"]
    assert report["summary"].startswith("知识库命中")
    a07_call = next(c for c in budget["model_calls"] if c["purpose"] == "a07_synthesis")
    assert a07_call["degraded_reason"] == "INTERPRETATION_UNGROUNDED"
