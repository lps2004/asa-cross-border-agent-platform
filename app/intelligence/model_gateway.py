# -*- coding: utf-8 -*-
"""Unified ModelGateway for ASA v0.3 M2 (rule / scripted / live NVIDIA NIM)."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
import jsonschema

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.infrastructure.metrics import (
    record_model_call,
    record_model_degraded,
    record_model_retry,
    record_model_tokens,
)

DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
Handler = Callable[[str, list[dict[str, str]]], Any]


@dataclass(frozen=True)
class ModelConfig:
    mode: str = "rule"
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    fallback_models: tuple[str, ...] = ()
    api_key: str | None = field(default=None, repr=False)
    timeout_s: float = 20.0
    max_retries: int = 1
    retry_backoff_s: float = 0.5
    max_tokens: int = 1024
    temperature: float = 0.0
    enable_thinking: bool = False

    @classmethod
    def from_env(cls) -> "ModelConfig":
        mode = (os.environ.get("ASA_MODEL_MODE") or "rule").strip().lower()
        fallback = tuple(
            m.strip() for m in (os.environ.get("ASA_LLM_FALLBACK_MODELS") or "").split(",") if m.strip()
        )
        timeout_raw = os.environ.get("ASA_LLM_TIMEOUT_S", "20")
        retries_raw = os.environ.get("ASA_LLM_MAX_RETRIES", "1")
        backoff_raw = os.environ.get("ASA_LLM_RETRY_BACKOFF_S", "0.5")
        thinking_raw = (os.environ.get("ASA_LLM_ENABLE_THINKING") or "0").strip().lower()
        return cls(
            mode=mode,
            base_url=os.environ.get("ASA_LLM_BASE_URL") or DEFAULT_BASE_URL,
            model=os.environ.get("ASA_LLM_MODEL") or DEFAULT_MODEL,
            fallback_models=fallback,
            api_key=(os.environ.get("ASA_LLM_API_KEY") or "").strip() or None,
            timeout_s=float(timeout_raw),
            max_retries=max(0, int(retries_raw)),
            retry_backoff_s=max(0.0, float(backoff_raw)),
            enable_thinking=thinking_raw in {"1", "true", "yes", "on"},
        )


@dataclass(frozen=True)
class ModelResponse:
    mode: str
    model: str
    model_version: str
    content: str
    structured: Any | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    attempts: int
    degraded: bool = False
    degraded_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "model": self.model,
            "model_version": self.model_version,
            "content": self.content,
            "structured": self.structured,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": self.latency_ms,
            "attempts": self.attempts,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
        }


def _validate_messages(messages: Any) -> None:
    if not isinstance(messages, list) or not messages:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "messages must be a non-empty list")
    for msg in messages:
        if not isinstance(msg, dict) or not isinstance(msg.get("role"), str) or not isinstance(msg.get("content"), str):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "each message needs string role/content")


def _strip_code_fence(content: str) -> str:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    # Some providers append a closing fence without opening one; strip only
    # trailing fence/backtick noise, still requiring the JSON value itself to
    # pass the full JSON Schema below.
    return text.rstrip("`").rstrip()


def _parse_structured(content: str, schema: dict[str, Any] | None) -> Any | None:
    if schema is None:
        return None
    text = _strip_code_fence(content)
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError) as exc:
        try:
            parsed, _end = json.JSONDecoder().raw_decode(text)
        except (ValueError, TypeError):
            raise AppError(ErrorCode.MODEL_OUTPUT_INVALID, "model output is not valid JSON") from exc
    try:
        jsonschema.Draft202012Validator(schema).validate(parsed)
    except jsonschema.ValidationError as exc:
        raise AppError(ErrorCode.MODEL_OUTPUT_INVALID, "model output failed JSON schema validation") from exc
    return parsed


class ModelGateway:
    def __init__(
        self,
        config: ModelConfig | None = None,
        *,
        client: httpx.Client | None = None,
        rule_handler: Handler | None = None,
        scripted_handler: Handler | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.config = config or ModelConfig.from_env()
        if self.config.mode not in {"rule", "scripted", "live"}:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported ASA_MODEL_MODE: {self.config.mode}")
        self._client = client
        self._rule_handler = rule_handler
        self._scripted_handler = scripted_handler
        self._sleep = sleep_fn or time.sleep

    def _local_response(
        self,
        *,
        mode: str,
        handler: Handler | None,
        purpose: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any] | None,
        budget: RunBudget | None,
        started: float,
        degraded: bool = False,
        degraded_reason: str | None = None,
    ) -> ModelResponse:
        if budget is not None:
            budget.reserve_model_call()
        if handler is None:
            record_model_call(mode, purpose, "error")
            raise AppError(ErrorCode.MODEL_UNAVAILABLE, f"no {mode} model handler configured")
        try:
            raw = handler(purpose, messages)
        except AppError:
            record_model_call(mode, purpose, "error")
            raise
        except Exception as exc:  # noqa: BLE001
            record_model_call(mode, purpose, "error")
            raise AppError(ErrorCode.MODEL_UNAVAILABLE, f"{mode} model handler failed") from exc
        try:
            if isinstance(raw, (dict, list)):
                content = json.dumps(raw, ensure_ascii=False, sort_keys=True)
                structured = _parse_structured(content, response_schema) if response_schema is not None else raw
            elif isinstance(raw, str):
                content = raw
                structured = _parse_structured(content, response_schema)
            else:
                raise AppError(ErrorCode.MODEL_OUTPUT_INVALID, "model handler returned unsupported type")
        except AppError:
            record_model_call(mode, purpose, "invalid_output")
            raise
        latency_ms = int((time.monotonic() - started) * 1000)
        record_model_call(mode, purpose, "success")
        return ModelResponse(
            mode=mode,
            model=f"{mode}-baseline",
            model_version=f"{mode}-v1",
            content=content,
            structured=structured,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            latency_ms=latency_ms,
            attempts=1,
            degraded=degraded,
            degraded_reason=degraded_reason,
        )

    def call(
        self,
        purpose: str,
        messages: list[dict[str, str]],
        *,
        response_schema: dict[str, Any] | None = None,
        budget: RunBudget | None = None,
        timeout_s: float | None = None,
        max_retries: int | None = None,
        max_tokens: int | None = None,
    ) -> ModelResponse:
        if not isinstance(purpose, str) or not purpose.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "purpose is required")
        if max_tokens is not None and (isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "max_tokens must be a positive integer")
        if timeout_s is not None and float(timeout_s) <= 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "timeout_s must be positive")
        _validate_messages(messages)
        started = time.monotonic()
        mode = self.config.mode
        if mode == "rule":
            return self._local_response(
                mode="rule", handler=self._rule_handler, purpose=purpose, messages=messages,
                response_schema=response_schema, budget=budget, started=started,
            )
        if mode == "scripted":
            return self._local_response(
                mode="scripted", handler=self._scripted_handler, purpose=purpose, messages=messages,
                response_schema=response_schema, budget=budget, started=started,
            )
        return self._call_live(
            purpose=purpose, messages=messages, response_schema=response_schema,
            budget=budget, started=started,
            timeout_s=float(timeout_s) if timeout_s is not None else self.config.timeout_s,
            max_retries=self.config.max_retries if max_retries is None else max(0, int(max_retries)),
            max_tokens=self.config.max_tokens if max_tokens is None else int(max_tokens),
        )

    def _retry_after_failure(self, attempt: int, max_retries: int, purpose: str) -> None:
        if attempt >= max_retries:
            return
        record_model_retry("live", purpose)
        delay = min(5.0, max(0.0, float(self.config.retry_backoff_s)) * (2 ** attempt))
        if delay > 0:
            self._sleep(delay)

    def _call_live(
        self,
        *,
        purpose: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any] | None,
        budget: RunBudget | None,
        started: float,
        timeout_s: float,
        max_retries: int,
        max_tokens: int,
    ) -> ModelResponse:
        if not self.config.api_key:
            raise AppError(ErrorCode.MODEL_UNAVAILABLE, "ASA_LLM_API_KEY is not configured")
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        models = [self.config.model]
        for fallback in self.config.fallback_models:
            if fallback and fallback not in models:
                models.append(fallback)
        total_attempts = 0
        last_error: AppError | None = None
        own_client = self._client is None
        client = self._client or httpx.Client(timeout=timeout_s)
        try:
            for model_name in models:
                payload = {
                    "model": model_name,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": self.config.temperature,
                }
                if not self.config.enable_thinking:
                    payload["chat_template_kwargs"] = {"enable_thinking": False}
                for attempt in range(max_retries + 1):
                    if budget is not None:
                        budget.reserve_model_call()
                    total_attempts += 1
                    try:
                        resp = client.post(url, json=payload, headers=headers, timeout=timeout_s)
                    except httpx.TimeoutException:
                        last_error = AppError(ErrorCode.MODEL_TIMEOUT, "model request timed out")
                        record_model_call("live", purpose, "timeout")
                        self._retry_after_failure(attempt, max_retries, purpose)
                        continue
                    except httpx.RequestError:
                        last_error = AppError(ErrorCode.MODEL_UNAVAILABLE, "model request failed")
                        record_model_call("live", purpose, "request_error")
                        self._retry_after_failure(attempt, max_retries, purpose)
                        continue
                    if resp.status_code == 429 or resp.status_code >= 500:
                        last_error = AppError(ErrorCode.MODEL_UNAVAILABLE, f"NVIDIA NIM returned HTTP {resp.status_code}")
                        record_model_call("live", purpose, "http_error")
                        self._retry_after_failure(attempt, max_retries, purpose)
                        continue
                    if resp.status_code != 200:
                        last_error = AppError(ErrorCode.MODEL_UNAVAILABLE, f"NVIDIA NIM returned HTTP {resp.status_code}")
                        record_model_call("live", purpose, "http_error")
                        break  # do not retry auth/4xx on the same model
                    try:
                        data = resp.json()
                        content = data["choices"][0]["message"]["content"]
                        if not isinstance(content, str) or not content.strip():
                            raise ValueError("empty content")
                    except (ValueError, KeyError, IndexError, TypeError):
                        last_error = AppError(ErrorCode.MODEL_OUTPUT_INVALID, "invalid model response payload")
                        record_model_call("live", purpose, "invalid_output")
                        self._retry_after_failure(attempt, max_retries, purpose)
                        continue
                    usage = data.get("usage") or {}
                    try:
                        structured = _parse_structured(content, response_schema)
                    except AppError as exc:
                        last_error = exc
                        record_model_call("live", purpose, "invalid_output")
                        self._retry_after_failure(attempt, max_retries, purpose)
                        continue
                    prompt_tokens = int(usage.get("prompt_tokens") or 0)
                    completion_tokens = int(usage.get("completion_tokens") or 0)
                    record_model_call("live", purpose, "success")
                    record_model_tokens("live", prompt_tokens, completion_tokens)
                    returned_model = str(data.get("model") or model_name)
                    return ModelResponse(
                        mode="live",
                        model=returned_model,
                        model_version=returned_model,
                        content=content,
                        structured=structured,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=int(usage.get("total_tokens") or 0),
                        latency_ms=int((time.monotonic() - started) * 1000),
                        attempts=total_attempts,
                    )
        finally:
            if own_client:
                client.close()
        raise last_error or AppError(ErrorCode.MODEL_UNAVAILABLE, "model unavailable")

    def call_with_degradation(
        self,
        purpose: str,
        messages: list[dict[str, str]],
        *,
        response_schema: dict[str, Any] | None = None,
        budget: RunBudget | None = None,
        timeout_s: float | None = None,
        max_retries: int | None = None,
        max_tokens: int | None = None,
    ) -> ModelResponse:
        """On live/scripted failure fall back to deterministic rule handler; mark degraded explicitly."""
        try:
            return self.call(
                purpose, messages, response_schema=response_schema, budget=budget,
                timeout_s=timeout_s, max_retries=max_retries, max_tokens=max_tokens,
            )
        except AppError as exc:
            if exc.code not in {
                ErrorCode.MODEL_UNAVAILABLE, ErrorCode.MODEL_TIMEOUT, ErrorCode.MODEL_OUTPUT_INVALID,
            }:
                raise
            if self._rule_handler is None:
                raise
            record_model_degraded(exc.code.value)
            return self._local_response(
                mode="rule", handler=self._rule_handler, purpose=purpose, messages=messages,
                response_schema=response_schema, budget=budget, started=time.monotonic(),
                degraded=True, degraded_reason=exc.code.value,
            )