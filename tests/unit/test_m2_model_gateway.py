# -*- coding: utf-8 -*-
"""M2 ModelGateway tests: rule/scripted/live (MockTransport), retries, budget, degradation."""
from __future__ import annotations

import json

import httpx
import pytest

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.intelligence import ModelConfig, ModelGateway

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "score": {"type": "number"}},
    "required": ["answer", "score"],
    "additionalProperties": False,
}


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_rule_and_scripted_modes_are_deterministic_and_schema_validated():
    rule = ModelGateway(
        ModelConfig(mode="rule"),
        rule_handler=lambda purpose, messages: {"answer": "ok", "score": 1},
    )
    r1 = rule.call("classify", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    r2 = rule.call("classify", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert r1.mode == "rule" and r1.structured == {"answer": "ok", "score": 1}
    assert r1.content == r2.content and r1.model_version == "rule-v1"
    assert r1.degraded is False

    scripted = ModelGateway(
        ModelConfig(mode="scripted"),
        scripted_handler=lambda purpose, messages: json.dumps({"answer": "s", "score": 2}),
    )
    r3 = scripted.call("classify", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert r3.mode == "scripted" and r3.structured == {"answer": "s", "score": 2}
    with pytest.raises(AppError) as err:
        scripted.call("bad", [{"role": "user", "content": "hi"}], response_schema={"type": "object", "required": ["x"]})
    assert err.value.code == ErrorCode.MODEL_OUTPUT_INVALID
    with pytest.raises(AppError) as err:
        ModelGateway(ModelConfig(mode="rule")).call("x", [{"role": "user", "content": "hi"}])
    assert err.value.code == ErrorCode.MODEL_UNAVAILABLE


def test_live_nvidia_nim_success_uses_configured_key_and_validates_schema():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
                "choices": [{"message": {"content": json.dumps({"answer": "live", "score": 0.9})}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            },
        )

    gw = ModelGateway(
        ModelConfig(mode="live", api_key="test-key-not-real", model="nvidia/nemotron-3.5-super-vl-120b-a12b"),
        client=_mock_client(handler),
    )
    res = gw.call("plan", [{"role": "user", "content": "hello"}], response_schema=SCHEMA)
    assert res.mode == "live" and res.structured == {"answer": "live", "score": 0.9}
    assert res.total_tokens == 17 and res.attempts == 1 and res.degraded is False
    assert seen["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key-not-real"
    assert seen["body"]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert res.model_version == "nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_live_retries_server_error_then_succeeds_and_counts_budget():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"answer": "retry", "score": 1})}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    budget = RunBudget(max_tool_calls=1, max_model_calls=3, timeout_s=30)
    gw = ModelGateway(ModelConfig(mode="live", api_key="k", max_retries=1), client=_mock_client(handler))
    res = gw.call("plan", [{"role": "user", "content": "hi"}], response_schema=SCHEMA, budget=budget)
    assert res.structured == {"answer": "retry", "score": 1}
    assert res.attempts == 2 and calls["n"] == 2
    assert budget.snapshot()["model_calls"] == 2
    third = gw.call("plan", [{"role": "user", "content": "again"}], response_schema=SCHEMA, budget=budget)
    assert third.attempts == 1
    assert budget.snapshot()["model_calls"] == 3
    with pytest.raises(AppError) as err:
        gw.call("plan", [{"role": "user", "content": "over"}], response_schema=SCHEMA, budget=budget)
    assert err.value.code == ErrorCode.BUDGET_EXHAUSTED


def test_live_timeout_exhausts_retries_and_missing_key_fails_fast():
    def timeout_handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    gw = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=1),
        client=_mock_client(timeout_handler),
    )
    with pytest.raises(AppError) as err:
        gw.call("x", [{"role": "user", "content": "hi"}])
    assert err.value.code == ErrorCode.MODEL_TIMEOUT

    called = {"n": 0}

    def should_not_call(request):
        called["n"] += 1
        return httpx.Response(200, json={})

    gw_no_key = ModelGateway(
        ModelConfig(mode="live", api_key=None),
        client=_mock_client(should_not_call),
    )
    with pytest.raises(AppError) as err:
        gw_no_key.call("x", [{"role": "user", "content": "hi"}])
    assert err.value.code == ErrorCode.MODEL_UNAVAILABLE
    assert called["n"] == 0


def test_live_invalid_schema_and_degradation_to_rules_only():
    def bad_schema(request):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"answer": "x"})}}],
        })

    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    # schema invalid after retries -> MODEL_OUTPUT_INVALID
    gw_bad = ModelGateway(ModelConfig(mode="live", api_key="k", max_retries=0), client=_mock_client(bad_schema))
    with pytest.raises(AppError) as err:
        gw_bad.call("x", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert err.value.code == ErrorCode.MODEL_OUTPUT_INVALID

    # live failure + rule handler -> explicit degraded response
    gw = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=0),
        client=_mock_client(timeout),
        rule_handler=lambda purpose, messages: {"answer": "fallback", "score": 0},
    )
    res = gw.call_with_degradation("plan", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert res.mode == "rule" and res.degraded is True
    assert res.degraded_reason == "MODEL_TIMEOUT"
    assert res.structured == {"answer": "fallback", "score": 0}

    # without rule handler, degradation re-raises the original model error
    gw2 = ModelGateway(ModelConfig(mode="live", api_key="k", max_retries=0), client=_mock_client(timeout))
    with pytest.raises(AppError) as err:
        gw2.call_with_degradation("plan", [{"role": "user", "content": "hi"}])
    assert err.value.code == ErrorCode.MODEL_TIMEOUT


def test_model_config_from_env(monkeypatch):
    monkeypatch.setenv("ASA_MODEL_MODE", "live")
    monkeypatch.setenv("ASA_LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("ASA_LLM_MODEL", "nvidia/test-model")
    monkeypatch.setenv("ASA_LLM_FALLBACK_MODELS", "m1, m2")
    monkeypatch.setenv("ASA_LLM_API_KEY", "secret-value")
    cfg = ModelConfig.from_env()
    assert cfg.mode == "live" and cfg.base_url == "https://example.invalid/v1"
    assert cfg.model == "nvidia/test-model" and cfg.fallback_models == ("m1", "m2")
    assert cfg.api_key == "secret-value"
    assert "secret-value" not in repr(cfg)


def test_invalid_mode_and_messages_rejected():
    with pytest.raises(AppError) as err:
        ModelGateway(ModelConfig(mode="bogus"))
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    gw = ModelGateway(ModelConfig(mode="rule"), rule_handler=lambda p, m: "ok")
    with pytest.raises(AppError) as err:
        gw.call("x", [])
    assert err.value.code == ErrorCode.INVALID_ARGUMENT