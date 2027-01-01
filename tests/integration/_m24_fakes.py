# -*- coding: utf-8 -*-
"""Shared deterministic fake model payloads for M24 live integration tests."""
from __future__ import annotations

from typing import Any


def domain_role_from_system(system: str) -> str | None:
    """Return A03..A06 when the prompt is a domain-insight system prompt."""
    for code in ("A03", "A04", "A05", "A06"):
        if f"你是 {code} " in system:
            return code
    return None


def a02_query_plan_payload(ctx: dict[str, Any]) -> dict[str, Any]:
    """Valid A02 query plan that echoes the task subquestions and base query."""
    return {
        "subquestions": list(ctx.get("task_subquestions") or []),
        "queries": [str(ctx.get("base_query") or "补货策略")[:200]],
        "tools": ["agentic_retrieve"],
    }


def domain_insight_payload(ctx: dict[str, Any], role_code: str) -> dict[str, Any]:
    """Valid AGENT_INSIGHT payload grounded only in this domain's context."""
    refs = [str(c) for c in (ctx.get("citations") or []) if isinstance(c, str) and c][:1]
    base = str(ctx.get("base_summary") or "").strip()[:300] or "本域规则结果已生成。"
    return {
        "headline": "本域专域洞察（只读）",
        "key_points": [{"text": base, "evidence_refs": refs}],
        "risks": [],
        "recommendations": [],
        "evidence_refs": refs,
    }


def replan_payload(
    ctx: dict[str, Any],
    *,
    queries: list[str] | None = None,
    tools: list[str] | None = None,
    assignments: list[dict[str, str]] | None = None,
    focus: str = "按证据缺口补充只读检索",
) -> dict[str, Any]:
    """Valid A01 replan brief derived from the allowed roles/tools in context."""
    allowed_roles = list(ctx.get("allowed_roles") or [])
    if assignments is None:
        assignments = [
            {"agent_role": role, "task": f"基于补充证据完成 {role} 只读分析职责。"}
            for role in allowed_roles
        ][:4]
    return {
        "focus": focus,
        "subquestions": ["补充知识证据"],
        "queries": list(queries or [str(ctx.get("fallback_query") or "补货策略")[:200]]),
        "tools": list(tools or ["agentic_retrieve"]),
        "assignments": assignments,
    }
