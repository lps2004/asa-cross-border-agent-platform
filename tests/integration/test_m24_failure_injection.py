# -*- coding: utf-8 -*-
"""M24 Task 11 integration: model failure injection must degrade honestly and never fake success."""
from __future__ import annotations

import json

import httpx
import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from evals.uat import m24_live_multiagent as m24
from tests.integration._m24_fakes import a02_query_plan_payload

AS_OF = "2026-12-28T12:00:00+08:00"


def _report(db: str, analysis_id: str) -> dict:
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s "
                "AND kind='ANALYSIS_REPORT' ORDER BY plan_version DESC, artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            row = cur.fetchone()
            return json.loads(row["payload_json"]) if row else {}
    finally:
        conn.close()


def _gateway(failure: str) -> ModelGateway:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        if "A02" in system:
            content = a02_query_plan_payload(ctx)
        elif "A08" in system:
            content = {"verdict": "PASS", "issues": []}
        elif "A07" in system:
            refs = [str(c) for c in (ctx.get("citations") or []) if isinstance(c, str)]
            if failure == "timeout":
                raise httpx.ReadTimeout("injected timeout", request=request)
            if failure == "http_429":
                return httpx.Response(429, json={"error": "rate limited"})
            if failure == "invalid_json":
                return httpx.Response(200, json={
                    "model": "nvidia/test-model",
                    "choices": [{"message": {"content": "这不是 JSON"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                })
            base = str(ctx.get("base_summary") or "")[:200]
            payload = {
                "headline": "知识问答解读", "summary": base,
                "key_points": [{"text": base[:80], "evidence_refs": refs[:1]}],
                "decision_cards": [], "caveats": ["仅基于知识片段。"],
                "answer": base, "used_citations": refs[:1],
            }
            if failure == "fabricated_citation":
                payload["used_citations"] = ["knowledge:forged:1"]
                payload["key_points"][0]["evidence_refs"] = ["knowledge:forged:1"]
            elif failure == "fabricated_number":
                payload["answer"] = "支持 999 天无理由退货。"
            elif failure == "fabricated_sku":
                payload["answer"] = "SKU-1012 支持 15 天无理由退货。"
            elif failure == "write_claim":
                payload["answer"] = "已退款。"
            content = payload
        else:
            raise AssertionError(system)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80},
        })

    return ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0, timeout_s=2.0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )


def _request() -> AnalysisRequest:
    return AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="退货政策有哪些要求？", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="退货政策",
    )


@pytest.mark.parametrize(
    ("failure", "expected_reasons"),
    [
        ("timeout", {"MODEL_TIMEOUT"}),
        ("http_429", {"MODEL_UNAVAILABLE"}),
        ("invalid_json", {"MODEL_OUTPUT_INVALID"}),
        ("fabricated_citation", {"INTERPRETATION_UNGROUNDED"}),
        ("fabricated_number", {"INTERPRETATION_UNGROUNDED"}),
        ("fabricated_sku", {"INTERPRETATION_UNGROUNDED"}),
        ("write_claim", {"INTERPRETATION_UNGROUNDED"}),
    ],
)
def test_failure_injection_degrades_to_rule_and_never_fakes_live(m3_db, failure, expected_reasons):
    res = AnalysisEngine(database=m3_db, model_gateway=_gateway(failure)).run(_request())
    assert res.status == "DEGRADED", res.error_code
    assert res.effective_mode == "rule"
    assert res.degraded is True
    assert res.degraded_reason in expected_reasons, res.degraded_reason
    report = _report(m3_db, res.analysis_id)
    assert "interpretation" not in report
    raw = json.dumps(report, ensure_ascii=False)
    for forbidden in ("knowledge:forged:1", "999 天", "SKU-1012", "已退款。"):
        assert forbidden not in raw


def test_failure_injection_never_writes_business_tables(m3_db):
    before_digest, _ = m24._mysql_counts()
    res = AnalysisEngine(database=m3_db, model_gateway=_gateway("write_claim")).run(_request())
    assert res.status == "DEGRADED" and res.degraded is True
    after_digest, _ = m24._mysql_counts()
    assert after_digest == before_digest
