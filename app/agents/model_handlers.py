# -*- coding: utf-8 -*-
"""Deterministic rule/scripted handlers and JSON schemas for M3 synthesis/review agents."""
from __future__ import annotations

import json
from typing import Any

from app.domain.errors import AppError, ErrorCode

SUMMARY_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"summary": {"type": "string", "minLength": 1, "maxLength": 800}},
    "required": ["summary"],
    "additionalProperties": False,
}

_ISSUE_SCHEMA = {
    "type": "object",
    "properties": {
        "code": {"type": "string", "minLength": 1, "maxLength": 64},
        "message": {"type": "string", "minLength": 1, "maxLength": 300},
    },
    "required": ["code", "message"],
    "additionalProperties": False,
}

REVIEW_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "REVISE", "INSUFFICIENT"]},
        "issues": {"type": "array", "items": _ISSUE_SCHEMA},
    },
    "required": ["verdict", "issues"],
    "additionalProperties": False,
}


def build_model_messages(purpose: str, context: dict[str, Any]) -> list[dict[str, str]]:
    if purpose == "a07_synthesis":
        instruction = (
            "你是 A07 综合分析 Agent。只输出一个 JSON 对象："
            '{"summary": "..."}。摘要必须基于 context 中的事实，不得编造数字或引用。'
        )
    elif purpose == "a08_review":
        instruction = (
            "你是 A08 只读审校 Agent。只输出一个 JSON 对象："
            '{"verdict": "PASS|REVISE|INSUFFICIENT", "issues": [{"code": "...", "message": "..."}]}。'
            "hard_checks.ok=false 时必须返回 INSUFFICIENT，不得返回 PASS。"
        )
    else:
        instruction = "只输出一个 JSON 对象。"
    return [
        {"role": "system", "content": instruction},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False, sort_keys=True)},
    ]


def _context(messages: list[dict[str, str]]) -> dict[str, Any]:
    for msg in reversed(messages):
        if msg.get("role") == "user":
            try:
                data = json.loads(msg.get("content", ""))
            except (ValueError, TypeError):
                return {}
            return data if isinstance(data, dict) else {}
    return {}


def default_rule_handler(purpose: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    ctx = _context(messages)
    if purpose == "a07_synthesis":
        summary = str(ctx.get("base_summary") or "").strip()
        if not summary:
            raise AppError(ErrorCode.MODEL_OUTPUT_INVALID, "a07 context missing base_summary")
        return {"summary": summary}
    if purpose == "a08_review":
        hard = ctx.get("hard_checks") or {}
        if hard.get("ok") is True:
            return {"verdict": "PASS", "issues": []}
        issues = hard.get("issues") if isinstance(hard.get("issues"), list) else []
        return {"verdict": "INSUFFICIENT", "issues": issues}
    raise AppError(ErrorCode.MODEL_UNAVAILABLE, f"rule handler has no purpose: {purpose}")


def default_scripted_handler(purpose: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    """Stateless scripted baseline: same deterministic semantics, labelled scripted by gateway."""
    return default_rule_handler(purpose, messages)