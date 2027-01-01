# -*- coding: utf-8 -*-
"""M24 Task 1: purpose model settings, live call audit and effective mode payload."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app.agents.engine import AnalysisEngine
from app.agents.model_handlers import PURPOSE_MODEL_SETTINGS
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.intelligence import ModelConfig, ModelGateway


SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _state(mode="live", max_model_calls=3):
    return {
        "mode": mode,
        "budget": RunBudget(max_tool_calls=2, max_model_calls=max_model_calls, timeout_s=30.0),
        "request": SimpleNamespace(scene="PRODUCT_SELECTION"),
        "tokens": 0,
        "degraded": False,
        "degraded_reason": None,
        "model_calls": [],
        "replans_used": 0,
    }


def test_purpose_settings_cover_m24_roles_and_positive_limits():
    for purpose in (
        "a01_coordination", "a02_query_plan", "a03_domain_insight",
        "a04_domain_insight", "a05_domain_insight", "a06_domain_insight",
        "a07_synthesis", "a08_review",
    ):
        setting = PURPOSE_MODEL_SETTINGS[purpose]
        assert setting["max_tokens"] > 0
        assert setting["timeout_s"] > 0
        assert setting["prompt_version"]


def test_live_call_supports_per_call_max_tokens_override():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={
            "model": "nvidia/test",
            "choices": [{"message": {"content": json.dumps({"summary": "ok"})}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_tokens=1024),
        client=_mock_client(handler),
    )
    response = gateway.call(
        "a07_synthesis", [{"role": "user", "content": "hi"}],
        response_schema=SCHEMA, max_tokens=2048, timeout_s=12.5,
    )
    assert response.structured == {"summary": "ok"}
    assert seen["body"]["max_tokens"] == 2048
    assert seen["body"]["chat_template_kwargs"] == {"enable_thinking": False}

    with pytest.raises(AppError) as err:
        gateway.call(
            "a07_synthesis", [{"role": "user", "content": "hi"}],
            response_schema=SCHEMA, max_tokens=0,
        )
    assert err.value.code == ErrorCode.INVALID_ARGUMENT


def test_live_call_accepts_fenced_json_and_respects_thinking_flag(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={
            "model": "nvidia/test",
            "choices": [{"message": {"content": "```json\n{\"summary\": \"fenced\"}\n```"}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k", enable_thinking=True),
        client=_mock_client(handler),
    )
    response = gateway.call("a07_synthesis", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert response.structured == {"summary": "fenced"}
    assert "chat_template_kwargs" not in seen["body"]

    monkeypatch.setenv("ASA_LLM_ENABLE_THINKING", "false")
    assert ModelConfig.from_env().enable_thinking is False
    monkeypatch.setenv("ASA_LLM_ENABLE_THINKING", "true")
    assert ModelConfig.from_env().enable_thinking is True


def test_live_call_keeps_first_valid_json_when_model_repeats_output():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "nvidia/test",
            "choices": [{"message": {"content": '{"summary":"first"}\\n{"summary":"second"}'}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 4, "total_tokens": 8},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k"),
        client=_mock_client(handler),
    )
    response = gateway.call("a07_synthesis", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert response.structured == {"summary": "first"}


def test_call_with_degradation_forwards_max_tokens_to_live_call():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(503, json={"error": "busy"})

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=0, max_tokens=512),
        client=_mock_client(handler),
        rule_handler=lambda purpose, messages: {"summary": "fallback"},
    )
    response = gateway.call_with_degradation(
        "a08_review", [{"role": "user", "content": "hi"}],
        response_schema=SCHEMA, max_tokens=900, timeout_s=15.0,
    )
    assert seen["body"]["max_tokens"] == 900
    assert response.mode == "rule" and response.degraded is True
    assert response.degraded_reason == "MODEL_UNAVAILABLE"
    assert response.structured == {"summary": "fallback"}


def test_engine_call_model_records_live_audit_and_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["max_tokens"] == PURPOSE_MODEL_SETTINGS["a07_synthesis"]["max_tokens"]
        return httpx.Response(200, json={
            "model": "nvidia/nemotron-test",
            "choices": [{"message": {"content": json.dumps({"summary": "live result"})}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k", model="nvidia/nemotron-test"),
        client=_mock_client(handler),
    )
    engine = AnalysisEngine(database="unused", model_gateway=gateway)
    state = _state()
    response = engine._call_model(
        state, "A07", "a07_synthesis", [{"role": "user", "content": "hi"}],
        response_schema=SCHEMA,
    )
    assert response.structured == {"summary": "live result"}
    assert state["tokens"] == 28
    assert state["degraded"] is False
    assert len(state["model_calls"]) == 1
    record = state["model_calls"][0]
    assert record["role_code"] == "A07"
    assert record["agent_role"] == "synthesis"
    assert record["purpose"] == "a07_synthesis"
    assert record["mode"] == "live"
    assert record["model"] == "nvidia/nemotron-test"
    assert record["total_tokens"] == 28
    assert record["degraded"] is False
    assert record["prompt_version"] == PURPOSE_MODEL_SETTINGS["a07_synthesis"]["prompt_version"]

    payload = engine._budget_payload(state)
    assert payload["requested_mode"] == "live"
    assert payload["effective_mode"] == "live"
    assert payload["model_usage"]["live_calls"] == 1
    assert payload["model_usage"]["degraded_calls"] == 0
    assert payload["model_usage"]["total_tokens"] == 28


def test_engine_call_model_marks_degraded_fallback_and_effective_mode():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=0),
        client=_mock_client(timeout),
        rule_handler=lambda purpose, messages: {"summary": "rule fallback"},
    )
    engine = AnalysisEngine(database="unused", model_gateway=gateway)
    state = _state()
    response = engine._call_model(
        state, "A07", "a07_synthesis", [{"role": "user", "content": "hi"}],
        response_schema=SCHEMA,
    )
    assert response.mode == "rule" and response.degraded is True
    assert state["degraded"] is True
    assert state["degraded_reason"] == "MODEL_TIMEOUT"
    record = state["model_calls"][0]
    assert record["mode"] == "rule"
    assert record["degraded"] is True
    assert record["degraded_reason"] == "MODEL_TIMEOUT"
    payload = engine._budget_payload(state)
    assert payload["requested_mode"] == "live"
    assert payload["effective_mode"] == "rule"
    assert payload["model_usage"]["live_calls"] == 0
    assert payload["model_usage"]["degraded_calls"] == 1


def test_engine_call_model_records_failed_call_without_keys():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="secret-key-not-leak", max_retries=0),
        client=_mock_client(timeout),
    )
    engine = AnalysisEngine(database="unused", model_gateway=gateway)
    state = _state()
    with pytest.raises(AppError) as err:
        engine._call_model(
            state, "A08", "a08_review", [{"role": "user", "content": "hi"}],
            response_schema=SCHEMA,
        )
    assert err.value.code == ErrorCode.MODEL_TIMEOUT
    record = state["model_calls"][0]
    assert record["mode"] == "live"
    assert record["degraded"] is True
    assert record["error_code"] == "MODEL_TIMEOUT"
    payload = engine._budget_payload(state)
    assert "secret-key-not-leak" not in json.dumps(payload, ensure_ascii=False)


def test_rule_mode_records_baseline_call_as_non_live():
    engine = AnalysisEngine(database="unused")
    state = _state(mode="rule")
    state["request"] = SimpleNamespace(scene="PRODUCT_SELECTION")
    response = engine._call_model(
        state, "A07", "a07_synthesis",
        [{"role": "user", "content": json.dumps({"base_summary": "规则摘要"}, ensure_ascii=False)}],
        response_schema=SCHEMA,
    )
    assert response.mode == "rule"
    records = state["model_calls"]
    assert len(records) == 1
    assert records[0]["mode"] == "rule"
    assert records[0]["degraded"] is False
    payload = engine._budget_payload(state)
    assert payload["effective_mode"] == "rule"
    assert payload["model_usage"]["live_calls"] == 0
    assert payload["model_usage"]["rule_calls"] == 1
