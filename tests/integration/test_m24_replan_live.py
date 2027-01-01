# -*- coding: utf-8 -*-
"""M24 Task 10 integration: A01 live controlled replanning and hard guardrails."""
from __future__ import annotations

import json

import httpx
import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from tests.integration._m24_fakes import replan_payload

AS_OF = "2026-12-28T12:00:00+08:00"
FALLBACK_QUERY = "补货策略 安全库存 提前期 预算 WH-US-01"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _rows(db: str, sql: str, params=()):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _request():
    return AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="ZZZZ-NO-HIT", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="ZZZZ-NO-HIT",
    )


def _valid_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    refs = list(ctx.get("citations") or [])
    return {
        "headline": "退货政策知识库回答",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "decision_cards": [],
        "caveats": ["仅基于当前有效知识库片段。"],
        "answer": base,
        "used_citations": refs[:1],
    }


def _gateway(*, a02=None, a01=None):
    calls: list[str] = []
    a01_contexts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        if "A02" in system:
            calls.append("a02_query_plan")
            content = a02(ctx) if a02 is not None else {
                "subquestions": ["退货政策有哪些要求？"],
                "queries": ["ZZZZ-NO-HIT"],
                "tools": ["agentic_retrieve"],
            }
        elif "A01" in system:
            calls.append("a01_coordination")
            a01_contexts.append(ctx)
            content = a01(ctx) if a01 is not None else replan_payload(ctx, queries=["退货政策"])
        elif "A07" in system:
            calls.append("a07_synthesis")
            content = _valid_a07(ctx)
        elif "A08" in system:
            calls.append("a08_review")
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 55, "completion_tokens": 35, "total_tokens": 90},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    return gateway, calls, a01_contexts


def _budget(db: str, analysis_id: str) -> dict:
    rows = _rows(db, "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,))
    return _json(rows[0]["budget_json"])


def _bundle(db: str, analysis_id: str, plan_version: int) -> dict:
    rows = _rows(
        db,
        "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND plan_version=%s "
        "AND kind='EVIDENCE_BUNDLE' ORDER BY artifact_id DESC LIMIT 1",
        (analysis_id, plan_version),
    )
    return _json(rows[0]["payload_json"])


def _messages(db: str, analysis_id: str) -> list[dict]:
    rows = _rows(
        db,
        "SELECT plan_version, message_type, to_role, payload_json FROM agent_messages "
        "WHERE analysis_id=%s ORDER BY seq",
        (analysis_id,),
    )
    return [{**r, "payload_json": _json(r["payload_json"])} for r in rows]


def test_evidence_gap_triggers_live_a01_replan_and_completes_v2_with_trace(m3_db):
    gateway, calls, a01_contexts = _gateway()
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())

    assert res.status == "COMPLETED", res.error_code
    assert res.plan_version == 2
    assert calls == ["a02_query_plan", "a01_coordination", "a07_synthesis", "a08_review"]
    assert len(a01_contexts) == 1
    ctx = a01_contexts[0]
    assert ctx["replan_request"] is True
    assert ctx["gaps"] == ["KNOWLEDGE_NO_HIT"]
    assert ctx["scene"] == "KNOWLEDGE"
    assert ctx["allowed_tools"]
    assert ctx["fallback_query"] == FALLBACK_QUERY
    assert "replenishment" not in ctx["allowed_roles"]

    v1 = _bundle(m3_db, res.analysis_id, 1)
    v2 = _bundle(m3_db, res.analysis_id, 2)
    assert v1["gaps"] == ["KNOWLEDGE_NO_HIT"]
    assert v2["gaps"] == []
    assert v2["query_plan"] == {
        "stage": "replan",
        "source": "replan_llm",
        "subquestions": ["补充知识证据"],
        "queries": ["退货政策"],
        "tools": ["agentic_retrieve"],
    }
    assert any(item["type"] == "KNOWLEDGE" for item in v2["items"])

    budgets = _budget(m3_db, res.analysis_id)
    assert budgets["replans_used"] == 1 and budgets["max_replans"] == 1
    a01_calls = [c for c in budgets["model_calls"] if c["purpose"] == "a01_coordination"]
    assert len(a01_calls) == 1
    assert a01_calls[0]["mode"] == "live" and a01_calls[0]["degraded"] is False
    assert a01_calls[0]["role_code"] == "A01"

    msgs = _messages(m3_db, res.analysis_id)
    replan_plan = next(
        m["payload_json"] for m in msgs
        if m["plan_version"] == 2 and m["message_type"] == "replan_plan"
    )
    assert replan_plan["focus"] == "按证据缺口补充只读检索"
    assert replan_plan["queries"] == ["退货政策"]
    assert replan_plan["tools"] == ["agentic_retrieve"]
    assert replan_plan["route_source"] == "replan_llm"
    assert replan_plan["model"] == {"mode": "live", "model": "nvidia/test-model"}
    assigned = {
        m["to_role"]: m["payload_json"] for m in msgs
        if m["plan_version"] == 2 and m["message_type"] == "task_assignment"
    }
    assert {"evidence", "synthesis", "review"} <= set(assigned)
    for payload in assigned.values():
        assert payload["route_source"] == "replan_llm"
        assert payload["queries"] == ["退货政策"]
        assert payload["tools"] == ["agentic_retrieve"]
        assert payload["focus"] == "按证据缺口补充只读检索"


@pytest.mark.parametrize(
    "bad_a01,expected_reason",
    [
        pytest.param(
            lambda ctx: {
                **replan_payload(ctx, queries=["退货政策"]),
                "tools": ["agentic_retrieve", "approve_purchase_order"],
            },
            "MODEL_OUTPUT_INVALID",
            id="new-tool-schema-rejected",
        ),
        pytest.param(
            lambda ctx: {
                **replan_payload(ctx),
                "assignments": [{"agent_role": "replenishment", "task": "越权执行补货域任务"}],
            },
            "REPLAN_INVALID",
            id="role-outside-scene-whitelist",
        ),
        pytest.param(lambda ctx: "{not-json", "MODEL_OUTPUT_INVALID", id="invalid-json"),
    ],
)
def test_illegal_a01_replan_falls_back_to_fixed_query(m3_db, bad_a01, expected_reason):
    gateway, calls, _ = _gateway(a01=bad_a01)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())

    assert res.status == "DEGRADED"
    assert res.effective_mode == "rule"
    assert res.error_code == expected_reason
    assert res.plan_version == 2
    assert calls == ["a02_query_plan", "a01_coordination", "a07_synthesis", "a08_review"]
    v2 = _bundle(m3_db, res.analysis_id, 2)
    assert v2["gaps"] == []
    assert v2["query_plan"] == {
        "stage": "replan",
        "source": "replan_rule_fallback",
        "subquestions": ["补充知识证据"],
        "queries": [FALLBACK_QUERY],
        "tools": ["agentic_retrieve"],
    }
    assert any(item["type"] == "KNOWLEDGE" for item in v2["items"])
    budget = _budget(m3_db, res.analysis_id)
    a01_call = next(c for c in budget["model_calls"] if c["purpose"] == "a01_coordination")
    assert a01_call["degraded"] is True and a01_call["degraded_reason"] == expected_reason
    replan_plan = next(
        m["payload_json"] for m in _messages(m3_db, res.analysis_id)
        if m["plan_version"] == 2 and m["message_type"] == "replan_plan"
    )
    assert replan_plan["queries"] == [FALLBACK_QUERY]
    assert replan_plan["tools"] == ["agentic_retrieve"]
    assert replan_plan["route_source"] == "replan_rule_fallback"
    assert replan_plan["model"] is None


def test_second_evidence_gap_is_blocked_and_never_creates_plan_3_or_second_replan(m3_db):
    def a01(ctx):
        return replan_payload(ctx, queries=["ZZZZ-STILL-NO-HIT"])

    gateway, calls, _ = _gateway(a01=a01)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())

    assert res.status == "BLOCKED"
    assert res.error_code == "EVIDENCE_INSUFFICIENT"
    assert calls == ["a02_query_plan", "a01_coordination"]
    plans = _rows(
        m3_db,
        "SELECT plan_version FROM analysis_plans WHERE analysis_id=%s ORDER BY plan_version",
        (res.analysis_id,),
    )
    assert [p["plan_version"] for p in plans] == [1, 2]
    v2 = _bundle(m3_db, res.analysis_id, 2)
    assert v2["gaps"] == ["KNOWLEDGE_NO_HIT"]
    budget = _budget(m3_db, res.analysis_id)
    assert budget["replans_used"] == 1 and budget["max_replans"] == 1
    a01_calls = [c for c in budget["model_calls"] if c["purpose"] == "a01_coordination"]
    assert len(a01_calls) == 1
    assert not _rows(m3_db, "SELECT 1 FROM agent_artifacts WHERE analysis_id=%s AND plan_version>=3", (res.analysis_id,))
    assert not _rows(m3_db, "SELECT 1 FROM analysis_plans WHERE analysis_id=%s AND plan_version>=3", (res.analysis_id,))
    assert not _rows(m3_db, "SELECT 1 FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,))
