# -*- coding: utf-8 -*-
"""M24 Task 2: A01 live coordinator routing and controlled task brief."""
from __future__ import annotations

import json

import httpx

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.infrastructure.budget import RunBudget
from app.intelligence import ModelConfig, ModelGateway


AS_OF = "2026-12-28T12:00:00+08:00"


def _request(question="请帮我看看最近哪个方向更值得投入", **overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question=question, warehouse_id="WH-US-01", as_of=AS_OF,
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _state(request=None, mode="live", max_model_calls=4):
    request = request or _request()
    return {
        "analysis_id": "ANL-M24-T2",
        "mode": mode,
        "budget": RunBudget(max_tool_calls=4, max_model_calls=max_model_calls, timeout_s=60.0),
        "request": request,
        "tokens": 0,
        "degraded": False,
        "degraded_reason": None,
        "model_calls": [],
        "replans_used": 0,
        "plan_version": 1,
    }


def _coordinator_payload(**overrides):
    payload = {
        "scene": "PRODUCT_SELECTION",
        "confidence": 0.92,
        "rationale": "问题关注方向选择，属于选品评估。",
        "focus": "识别值得优先评估的商品方向",
        "subquestions": ["哪些候选值得小范围试销？", "主要风险是什么？"],
        "assignments": [
            {"agent_role": "evidence", "task": "收集选品所需的只读证据与市场快照。"},
            {"agent_role": "replenishment", "task": "整理候选评分、毛利与数据缺口。"},
            {"agent_role": "synthesis", "task": "给出选择结论与理由。"},
            {"agent_role": "review", "task": "检查引用与只读边界。"},
        ],
    }
    payload.update(overrides)
    return payload


def _live_gateway(content_payload, *, max_retries=0, api_key="test-key"):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "nvidia/test-coordinator",
            "choices": [{"message": {"content": json.dumps(content_payload, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
        })

    return ModelGateway(
        ModelConfig(mode="live", api_key=api_key, model="nvidia/test-coordinator", max_retries=max_retries),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
        scripted_handler=default_scripted_handler,
    )


def test_live_coordinator_route_returns_llm_scene_and_controlled_task_brief():
    engine = AnalysisEngine(database="unused", model_gateway=_live_gateway(_coordinator_payload()))
    state = _state()
    route = engine._route_scene_live(state, state["request"])

    assert route["scene"] == "PRODUCT_SELECTION"
    assert route["route_source"] == "llm"
    assert route["confidence"] == 0.92
    assert route["fallback_reason"] is None
    brief = route["task_brief"]
    assert brief["focus"] == "识别值得优先评估的商品方向"
    assert brief["subquestions"] == ["哪些候选值得小范围试销？", "主要风险是什么？"]
    assert [a["agent_role"] for a in brief["assignments"]] == [
        "evidence", "replenishment", "synthesis", "review",
    ]
    assert all(a["task"] for a in brief["assignments"])

    assert state["route"] == route
    assert len(state["model_calls"]) == 1
    call = state["model_calls"][0]
    assert call["role_code"] == "A01"
    assert call["agent_role"] == "coordinator"
    assert call["purpose"] == "a01_coordination"
    assert call["mode"] == "live"
    payload = engine._budget_payload(state)
    assert payload["route_source"] == "llm"
    assert payload["route"]["scene"] == "PRODUCT_SELECTION"
    assert payload["model_usage"]["live_calls"] == 1


def test_live_coordinator_low_confidence_falls_back_to_keyword_route():
    engine = AnalysisEngine(
        database="unused",
        model_gateway=_live_gateway(_coordinator_payload(confidence=0.4)),
    )
    state = _state()
    route = engine._route_scene_live(state, state["request"])

    assert route["route_source"] == "rule_fallback"
    assert route["scene"] == "REPLENISHMENT"
    assert route["fallback_reason"] == "ROUTE_LOW_CONFIDENCE"
    assert state["degraded"] is True
    assert state["degraded_reason"] == "ROUTE_LOW_CONFIDENCE"
    assert [a["agent_role"] for a in route["task_brief"]["assignments"]] == [
        "evidence", "replenishment", "synthesis", "review",
    ]
    payload = engine._budget_payload(state)
    assert payload["route_source"] == "rule_fallback"
    assert payload["effective_mode"] == "rule"


def test_live_coordinator_invalid_assignment_role_for_scene_falls_back():
    # fulfillment is a valid role in the system but inactive for PRODUCT_SELECTION.
    payload = _coordinator_payload(assignments=[
        {"agent_role": "evidence", "task": "收集证据"},
        {"agent_role": "fulfillment", "task": "不应出现在选品场景"},
    ])
    engine = AnalysisEngine(database="unused", model_gateway=_live_gateway(payload))
    state = _state()
    route = engine._route_scene_live(state, state["request"])

    assert route["route_source"] == "rule_fallback"
    assert route["scene"] == "REPLENISHMENT"
    assert route["fallback_reason"] == "ROUTE_INVALID"
    assert state["degraded"] is True
    assert state["degraded_reason"] == "ROUTE_INVALID"


def test_live_coordinator_invalid_scene_output_falls_back_safely():
    engine = AnalysisEngine(
        database="unused",
        model_gateway=_live_gateway(_coordinator_payload(scene="NOT_A_SCENE")),
    )
    state = _state()
    route = engine._route_scene_live(state, state["request"])

    assert route["route_source"] == "rule_fallback"
    assert route["scene"] == "REPLENISHMENT"
    assert route["fallback_reason"] in {"ROUTE_INVALID", "MODEL_OUTPUT_INVALID"}
    assert state["degraded"] is True
    # Gateway rejected schema and returned deterministic fallback; original call is audited.
    assert state["model_calls"]
    assert state["model_calls"][0]["purpose"] == "a01_coordination"
    assert state["model_calls"][0]["role_code"] == "A01"


def test_live_coordinator_timeout_degrades_to_keyword_brief():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(timeout)),
        rule_handler=default_rule_handler,
        scripted_handler=default_scripted_handler,
    )
    engine = AnalysisEngine(database="unused", model_gateway=gateway)
    state = _state()
    route = engine._route_scene_live(state, state["request"])

    assert route["route_source"] == "rule_fallback"
    assert route["scene"] == "REPLENISHMENT"
    assert route["fallback_reason"] == "MODEL_TIMEOUT"
    assert state["degraded"] is True
    assert state["degraded_reason"] == "MODEL_TIMEOUT"
    assert state["model_calls"][0]["degraded"] is True
    assert state["model_calls"][0]["degraded_reason"] == "MODEL_TIMEOUT"


def test_live_coordinator_budget_exhaustion_falls_back_without_crashing():
    engine = AnalysisEngine(database="unused", model_gateway=_live_gateway(_coordinator_payload()))
    state = _state(max_model_calls=0)
    route = engine._route_scene_live(state, state["request"])

    assert route["route_source"] == "rule_fallback"
    assert route["scene"] == "REPLENISHMENT"
    assert route["fallback_reason"] == "BUDGET_EXHAUSTED"
    assert state["degraded"] is True
    assert state["degraded_reason"] == "BUDGET_EXHAUSTED"
    assert state["model_calls"][0]["error_code"] == "BUDGET_EXHAUSTED"


def test_explicit_scene_is_never_replaced_by_live_model():
    called = {"count": 0}

    def handler(request):
        called["count"] += 1
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(_coordinator_payload())}}],
            "usage": {"total_tokens": 10},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    engine = AnalysisEngine(database="unused", model_gateway=gateway)
    state = _state(request=_request(scene="KNOWLEDGE", question="随便问个问题"))
    route = engine._keyword_route_info(
        state["request"].question, state["request"].scene,
        route_source="explicit", confidence=1.0, rationale="显式场景参数优先",
    )
    assert route["scene"] == "KNOWLEDGE"
    assert route["route_source"] == "explicit"
    assert called["count"] == 0


def test_rule_and_scripted_route_info_remain_keyword_only():
    engine = AnalysisEngine(database="unused")
    route = engine._keyword_route_info("请做 WH-US-01 的选品评估", None, route_source="rule")
    assert route["scene"] == "PRODUCT_SELECTION"
    assert route["route_source"] == "rule"
    assert route["task_brief"]["focus"]
    assert route["task_brief"]["assignments"]
