# -*- coding: utf-8 -*-
"""M17 unit: ModelGateway exponential retry backoff and model metrics."""
from __future__ import annotations

import json

import httpx
import pytest

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.metrics import get_counter, reset_metrics
from app.intelligence.model_gateway import ModelConfig, ModelGateway

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def _response(answer: str = "ok", prompt_tokens: int = 3, completion_tokens: int = 2) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps({"answer": answer})}}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def _client(handler):
    transport = httpx.MockTransport(handler)
    return httpx.Client(transport=transport)


@pytest.fixture(autouse=True)
def _clean_metrics():
    reset_metrics()
    yield
    reset_metrics()


def test_retry_backoff_is_exponential_and_records_metrics():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 3:
            return httpx.Response(503, json={"error": "busy"})
        return _response()

    gw = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=3, retry_backoff_s=0.5),
        client=_client(handler),
        sleep_fn=sleeps.append,
    )
    res = gw.call("plan", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert res.attempts == 4 and res.structured == {"answer": "ok"}
    assert sleeps == [0.5, 1.0, 2.0]
    assert get_counter("asa_model_retries_total", mode="live", purpose="plan") == 3
    assert get_counter("asa_model_calls_total", mode="live", purpose="plan", outcome="http_error") == 3
    assert get_counter("asa_model_calls_total", mode="live", purpose="plan", outcome="success") == 1
    assert get_counter("asa_model_tokens_total", mode="live", kind="prompt") == 3
    assert get_counter("asa_model_tokens_total", mode="live", kind="completion") == 2


def test_retry_backoff_caps_at_five_seconds_and_skips_last_attempt():
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "down"})

    gw = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=2, retry_backoff_s=4.0),
        client=_client(handler),
        sleep_fn=sleeps.append,
    )
    with pytest.raises(AppError) as err:
        gw.call("plan", [{"role": "user", "content": "hi"}])
    assert err.value.code == ErrorCode.MODEL_UNAVAILABLE
    assert sleeps == [4.0, 5.0]
    assert get_counter("asa_model_retries_total", mode="live", purpose="plan") == 2


def test_non_retryable_4xx_does_not_retry_or_sleep():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"error": "unauthorized"})

    gw = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=2, retry_backoff_s=0.5),
        client=_client(handler),
        sleep_fn=sleeps.append,
    )
    with pytest.raises(AppError) as err:
        gw.call("plan", [{"role": "user", "content": "hi"}])
    assert err.value.code == ErrorCode.MODEL_UNAVAILABLE
    assert calls["n"] == 1 and sleeps == []
    assert get_counter("asa_model_retries_total", mode="live", purpose="plan") == 0
    assert get_counter("asa_model_calls_total", mode="live", purpose="plan", outcome="http_error") == 1


def test_fallback_switch_does_not_sleep_before_next_model():
    calls: list[str] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["model"])
        return httpx.Response(500, json={"error": "down"})

    gw = ModelGateway(
        ModelConfig(
            mode="live", api_key="k", max_retries=1, retry_backoff_s=0.5,
            model="primary", fallback_models=("fallback",),
        ),
        client=_client(handler),
        sleep_fn=sleeps.append,
    )
    with pytest.raises(AppError):
        gw.call("plan", [{"role": "user", "content": "hi"}])
    assert calls == ["primary", "primary", "fallback", "fallback"]
    # one retry sleep inside primary, one inside fallback; none between models
    assert sleeps == [0.5, 0.5]
    assert get_counter("asa_model_retries_total", mode="live", purpose="plan") == 2


def test_timeout_degrades_to_rule_and_records_degraded_metric():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    gw = ModelGateway(
        ModelConfig(mode="live", api_key="k", max_retries=1, retry_backoff_s=0.5),
        client=_client(handler),
        rule_handler=lambda purpose, messages: {"answer": "fallback"},
        sleep_fn=lambda _: None,
    )
    res = gw.call_with_degradation("plan", [{"role": "user", "content": "hi"}], response_schema=SCHEMA)
    assert res.mode == "rule" and res.degraded is True
    assert res.degraded_reason == "MODEL_TIMEOUT"
    assert res.structured == {"answer": "fallback"}
    assert get_counter("asa_model_degraded_total", reason="MODEL_TIMEOUT") == 1
    assert get_counter("asa_model_calls_total", mode="live", purpose="plan", outcome="timeout") == 2
    assert get_counter("asa_model_calls_total", mode="rule", purpose="plan", outcome="success") == 1
    assert get_counter("asa_model_retries_total", mode="live", purpose="plan") == 1


def test_model_config_from_env_reads_backoff_with_lower_bound(monkeypatch):
    monkeypatch.setenv("ASA_MODEL_MODE", "live")
    monkeypatch.setenv("ASA_LLM_RETRY_BACKOFF_S", "0.75")
    cfg = ModelConfig.from_env()
    assert cfg.retry_backoff_s == 0.75
    monkeypatch.setenv("ASA_LLM_RETRY_BACKOFF_S", "-3")
    assert ModelConfig.from_env().retry_backoff_s == 0.0
    monkeypatch.delenv("ASA_LLM_RETRY_BACKOFF_S", raising=False)
    assert ModelConfig.from_env().retry_backoff_s == 0.5