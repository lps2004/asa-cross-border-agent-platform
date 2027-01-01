# -*- coding: utf-8 -*-
"""M24 Task 8 integration: live A02 evidence query planning with read-only guardrails."""
from __future__ import annotations

import json

import httpx
import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import A02_ALLOWED_TOOLS, default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"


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


def _request(**overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="退货政策有哪些要求？", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="KNOWLEDGE", knowledge_query="退货政策",
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _valid_knowledge_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    refs = list(ctx.get("citations") or [])
    return {
        "headline": "退货政策知识库回答",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "decision_cards": [],
        "caveats": ["仅基于当前有效知识库片段，不包含外部实时政策。"],
        "answer": base,
        "used_citations": refs[:1],
    }


def _gateway(*, a02=None, a01=None, a07=None):
    calls: list[str] = []
    contexts: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        if "A02" in system:
            name = "a02_query_plan"
            content = a02(ctx) if a02 is not None else {
                "subquestions": list(ctx.get("task_subquestions") or []),
                "queries": [str(ctx.get("base_query") or "退货政策")[:200]],
                "tools": ["agentic_retrieve"],
            }
        elif "A01" in system:
            name = "a01_coordination"
            content = a01(ctx) if a01 is not None else {
                "focus": "补充退货政策证据", "subquestions": ["补充退货政策证据"],
                "queries": ["退货政策"], "tools": ["agentic_retrieve"],
            }
        elif "A07" in system:
            name = "a07_synthesis"
            content = (a07 or _valid_knowledge_a07)(ctx)
        elif "A08" in system:
            name = "a08_review"
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        calls.append(name)
        contexts.append((name, ctx))
        if isinstance(content, str):
            text = content
        else:
            text = json.dumps(content, ensure_ascii=False)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 40, "total_tokens": 100},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    return gateway, calls, contexts


def _bundle(db: str, analysis_id: str, plan_version: int | None = None):
    sql = (
        "SELECT plan_version, payload_json FROM agent_artifacts "
        "WHERE analysis_id=%s AND kind='EVIDENCE_BUNDLE'"
    )
    params: tuple = (analysis_id,)
    if plan_version is not None:
        sql += " AND plan_version=%s"
        params += (plan_version,)
    sql += " ORDER BY plan_version DESC, artifact_id DESC LIMIT 1"
    rows = _rows(db, sql, params)
    return _json(rows[0]["payload_json"]) if rows else None


def _budget(db: str, analysis_id: str) -> dict:
    rows = _rows(db, "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,))
    return _json(rows[0]["budget_json"])


def _messages(db: str, analysis_id: str) -> list[dict]:
    rows = _rows(
        db,
        "SELECT plan_version, message_type, from_role, to_role, payload_json "
        "FROM agent_messages WHERE analysis_id=%s ORDER BY seq",
        (analysis_id,),
    )
    return [{**r, "payload_json": _json(r["payload_json"])} for r in rows]


def test_a02_plan_queries_drive_retrieval_and_evidence_bundle(m3_db):
    plan = {
        "subquestions": ["退货政策有哪些要求？", "退款与退货时限如何规定？"],
        "queries": ["退货政策", "退货 退款 政策"],
        "tools": ["agentic_retrieve", "search_knowledge"],
    }
    gateway, calls, contexts = _gateway(a02=lambda ctx: plan)
    engine = AnalysisEngine(database=m3_db, model_gateway=gateway)
    tool_calls: list[tuple[str, dict]] = []
    real_tools = engine._tools()

    class SpyTools:
        def invoke(self, ctx, name, args):
            tool_calls.append((name, dict(args or {})))
            return real_tools.invoke(ctx, name, args)

    engine._tools = lambda: SpyTools()
    res = engine.run(_request())

    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == ["a02_query_plan", "a07_synthesis", "a08_review"]
    a02_ctx = next(ctx for name, ctx in contexts if name == "a02_query_plan")
    assert a02_ctx["scene"] == "KNOWLEDGE"
    assert a02_ctx["question"] == "退货政策有哪些要求？"
    assert a02_ctx["base_query"] == "退货政策"
    assert a02_ctx["allowed_tools"] == list(A02_ALLOWED_TOOLS)
    assert "approve_purchase_order" not in a02_ctx["allowed_tools"]

    retrieval_queries = [
        args.get("query") for name, args in tool_calls if name == "agentic_retrieve"
    ]
    assert retrieval_queries == ["退货政策", "退货 退款 政策"]
    assert {name for name, _ in tool_calls} <= set(A02_ALLOWED_TOOLS)

    bundle = _bundle(m3_db, res.analysis_id, 1)
    assert bundle["query_plan"] == {
        "stage": "initial",
        "source": "llm",
        "subquestions": ["退货政策有哪些要求？", "退款与退货时限如何规定？"],
        "queries": ["退货政策", "退货 退款 政策"],
        "tools": ["agentic_retrieve", "search_knowledge"],
    }
    assert bundle["gaps"] == []
    assert any(item["type"] == "KNOWLEDGE" for item in bundle["items"])
    budget = _budget(m3_db, res.analysis_id)
    assert [c["purpose"] for c in budget["model_calls"]] == [
        "a02_query_plan", "a07_synthesis", "a08_review",
    ]
    assert budget["model_usage"]["live_calls"] == 3


@pytest.mark.parametrize(
    "bad_a02",
    [
        pytest.param(
            lambda ctx: {
                "subquestions": ["退货政策"],
                "queries": ["退货政策", "退货 政策", "退货 退款", "退货 时限"],
                "tools": ["agentic_retrieve"],
            },
            id="too-many-queries",
        ),
        pytest.param(
            lambda ctx: {
                "subquestions": ["退货政策"],
                "queries": ["退货政策"],
                "tools": ["agentic_retrieve", "approve_purchase_order"],
            },
            id="new-tool",
        ),
        pytest.param(lambda ctx: "{not-json", id="invalid-json"),
    ],
)
def test_a02_invalid_plan_falls_back_to_existing_query_without_write_tools(m3_db, bad_a02):
    gateway, calls, _ = _gateway(a02=bad_a02)
    engine = AnalysisEngine(database=m3_db, model_gateway=gateway)
    tool_calls: list[str] = []
    real_tools = engine._tools()

    class SpyTools:
        def invoke(self, ctx, name, args):
            tool_calls.append(name)
            return real_tools.invoke(ctx, name, args)

    engine._tools = lambda: SpyTools()
    res = engine.run(_request())

    assert res.status == "DEGRADED"
    assert res.effective_mode == "rule"
    assert res.error_code == "MODEL_OUTPUT_INVALID"
    assert calls[0] == "a02_query_plan"
    assert "a07_synthesis" in calls and "a08_review" in calls
    bundle = _bundle(m3_db, res.analysis_id, 1)
    assert bundle["query_plan"] == {
        "stage": "initial",
        "source": "rule_fallback",
        "subquestions": ["退货政策有哪些要求？"],
        "queries": ["退货政策"],
        "tools": ["agentic_retrieve"],
    }
    assert bundle["gaps"] == []
    assert any(item["type"] == "KNOWLEDGE" for item in bundle["items"])
    budget = _budget(m3_db, res.analysis_id)
    a02_call = next(c for c in budget["model_calls"] if c["purpose"] == "a02_query_plan")
    assert a02_call["degraded"] is True
    assert a02_call["degraded_reason"] == "MODEL_OUTPUT_INVALID"
    assert budget["effective_mode"] == "rule"
    assert set(tool_calls) <= set(A02_ALLOWED_TOOLS)


def test_a02_no_hit_triggers_gap_and_one_live_replan_to_v2(m3_db):
    def a02(ctx):
        return {
            "subquestions": ["退货政策有哪些要求？"],
            "queries": ["ZZZZ-NO-HIT"],
            "tools": ["agentic_retrieve"],
        }

    def a01(ctx):
        assert ctx.get("replan_request") is True
        assert ctx["gaps"] == ["KNOWLEDGE_NO_HIT"]
        assert ctx["fallback_query"]
        assert ctx["allowed_tools"] == list(A02_ALLOWED_TOOLS)
        assert ctx["allowed_roles"]
        return {
            "focus": "补充退货政策证据",
            "subquestions": ["补充退货政策证据"],
            "queries": ["退货政策"],
            "tools": ["agentic_retrieve"],
            "assignments": [
                {"agent_role": role, "task": f"{role} 只读复核补充证据"}
                for role in ctx["allowed_roles"]
            ],
        }

    gateway, calls, contexts = _gateway(a02=a02, a01=a01)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())

    assert res.status == "COMPLETED", res.error_code
    assert res.plan_version == 2
    assert calls == ["a02_query_plan", "a01_coordination", "a07_synthesis", "a08_review"]
    v1 = _bundle(m3_db, res.analysis_id, 1)
    v2 = _bundle(m3_db, res.analysis_id, 2)
    assert v1["gaps"] == ["KNOWLEDGE_NO_HIT"]
    assert v1["query_plan"]["source"] == "llm"
    assert v2["gaps"] == []
    assert v2["query_plan"] == {
        "stage": "replan",
        "source": "replan_llm",
        "subquestions": ["补充退货政策证据"],
        "queries": ["退货政策"],
        "tools": ["agentic_retrieve"],
    }
    assert any(item["type"] == "KNOWLEDGE" for item in v2["items"])
    budget = _budget(m3_db, res.analysis_id)
    assert budget["replans_used"] == 1
    assert budget["max_replans"] == 1
    a01_calls = [c for c in budget["model_calls"] if c["purpose"] == "a01_coordination"]
    assert len(a01_calls) == 1 and a01_calls[0]["mode"] == "live" and not a01_calls[0]["degraded"]
    msgs = _messages(m3_db, res.analysis_id)
    by_type = {(m["plan_version"], m["message_type"]): m for m in msgs}
    assert ("KNOWLEDGE_NO_HIT" in by_type[(2, "replan_request")]["payload_json"]["gaps"])
    replan_plan = by_type[(2, "replan_plan")]["payload_json"]
    assert replan_plan["queries"] == ["退货政策"]
    assert replan_plan["tools"] == ["agentic_retrieve"]
    assert replan_plan["route_source"] == "replan_llm"
    assert replan_plan["focus"] == "补充退货政策证据"
    assigned = [
        m for m in msgs
        if m["plan_version"] == 2 and m["message_type"] == "task_assignment"
    ]
    assert {m["to_role"] for m in assigned} >= {"evidence", "synthesis", "review"}
    assert all(m["payload_json"]["route_source"] == "replan_llm" for m in assigned)
    assert all(m["payload_json"]["queries"] == ["退货政策"] for m in assigned)
