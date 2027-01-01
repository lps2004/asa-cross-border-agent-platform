# -*- coding: utf-8 -*-
"""A01 协调、路由与重规划简报 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

from typing import Any
from app.agents.contracts import (
    DEFAULT_AS_OF,
    AnalysisRequest,
    AnalysisResult,
    combine_review_verdict,
    evaluate_hard_checks,
)
from app.agents.dag import (
    ANALYSIS_BUDGET,
    ANALYSIS_ROLES,
    DB_ROLE_BY_CODE,
    SCENE_ACTIVE_ROLES,
    build_dag,
    build_replan_dag,
)
from app.agents.scenes import SCENES, route_scene
from app.agents.model_handlers import (
    A02_ALLOWED_TOOLS,
    A02_QUERY_PLAN_SCHEMA,
    AGENT_INSIGHT_RESPONSE_SCHEMA,
    COORDINATOR_REPLAN_RESPONSE_SCHEMA,
    COORDINATOR_RESPONSE_SCHEMA,
    PURPOSE_MODEL_SETTINGS,
    REVIEW_RESPONSE_SCHEMA,
    SUMMARY_RESPONSE_SCHEMA,
    build_model_messages,
    default_rule_handler,
    default_scripted_handler,
    interpretation_response_schema,
)
from app.domain.errors import AppError, ErrorCode
from app.agents.engine.constants import ROUTE_CONFIDENCE_THRESHOLD, _COORDINATOR_ROLE_WHITELIST, _DEFAULT_ROLE_TASK


class CoordinatorMixin:
    def _keyword_route_info(
        self,
        question: str,
        requested_scene: str | None = None,
        *,
        route_source: str = "rule",
        confidence: float = 1.0,
        rationale: str = "关键词规则路由",
        fallback_reason: str | None = None,
    ) -> dict[str, Any]:
        scene = route_scene(question, requested_scene)
        active_roles = [
            DB_ROLE_BY_CODE[role] for role in SCENE_ACTIVE_ROLES[scene] if role != "A01"
        ]
        text = str(question or "").strip()
        brief = {
            "focus": text[:300] or f"{scene} 只读分析",
            "subquestions": [text[:200]] if text else [],
            "assignments": [
                {"agent_role": role, "task": _DEFAULT_ROLE_TASK[role]} for role in active_roles
            ],
        }
        return {
            "scene": scene,
            "route_source": route_source,
            "confidence": float(confidence),
            "rationale": rationale,
            "task_brief": brief,
            "fallback_reason": fallback_reason,
        }

    def _route_scene_live(self, state: dict[str, Any], request: AnalysisRequest) -> dict[str, Any]:
        """A01 LLM router: explicit scene never reaches this method; failures fall back safely."""
        context = {
            "question": request.question,
            "warehouse_id": request.warehouse_id,
            "allowed_scenes": list(SCENES),
            "role_whitelist": list(_COORDINATOR_ROLE_WHITELIST),
            "scene_active_roles": {
                scene: [
                    DB_ROLE_BY_CODE[role] for role in roles if role != "A01"
                ]
                for scene, roles in SCENE_ACTIVE_ROLES.items()
            },
        }

        def _fallback(reason: str, rationale: str = "模型路由不可用或无效，回退关键词路由") -> dict[str, Any]:
            state["degraded"] = True
            state["degraded_reason"] = reason
            route = self._keyword_route_info(
                request.question, None,
                route_source="rule_fallback", confidence=0.0,
                rationale=rationale, fallback_reason=reason,
            )
            state["route"] = route
            return route

        try:
            response = self._call_model(
                state, "A01", "a01_coordination",
                build_model_messages("a01_coordination", context),
                response_schema=COORDINATOR_RESPONSE_SCHEMA,
            )
        except AppError as exc:
            return _fallback(exc.code.value)

        if response.degraded:
            return _fallback(response.degraded_reason or "MODEL_FALLBACK")

        output = response.structured
        if not isinstance(output, dict):
            return _fallback("ROUTE_INVALID", "模型返回的路由结构不合法，回退关键词路由")
        scene = output.get("scene")
        if not isinstance(scene, str) or scene not in SCENES:
            return _fallback("ROUTE_INVALID", "模型返回了未知场景，回退关键词路由")
        try:
            confidence = float(output.get("confidence"))
        except (TypeError, ValueError):
            return _fallback("ROUTE_INVALID", "模型未返回合法置信度，回退关键词路由")
        if confidence < ROUTE_CONFIDENCE_THRESHOLD:
            return _fallback("ROUTE_LOW_CONFIDENCE", "模型路由置信度不足，回退关键词路由")

        active_roles = [
            DB_ROLE_BY_CODE[role] for role in SCENE_ACTIVE_ROLES[scene] if role != "A01"
        ]
        allowed = set(active_roles)
        raw_assignments = output.get("assignments")
        if not isinstance(raw_assignments, list):
            return _fallback("ROUTE_INVALID", "模型未返回受控角色任务清单，回退关键词路由")
        model_tasks: dict[str, str] = {}
        for item in raw_assignments:
            if not isinstance(item, dict):
                return _fallback("ROUTE_INVALID", "模型任务分派结构不合法，回退关键词路由")
            role = item.get("agent_role")
            task = item.get("task")
            if role not in allowed or not isinstance(task, str) or not task.strip():
                return _fallback("ROUTE_INVALID", "模型任务分派超出场景角色白名单，回退关键词路由")
            model_tasks.setdefault(role, task.strip()[:300])
        assignments = [
            {"agent_role": role, "task": model_tasks.get(role, _DEFAULT_ROLE_TASK[role])}
            for role in active_roles
        ]
        focus = output.get("focus")
        rationale = output.get("rationale")
        raw_subquestions = output.get("subquestions")
        if (
            not isinstance(focus, str) or not focus.strip()
            or not isinstance(rationale, str) or not rationale.strip()
            or not isinstance(raw_subquestions, list)
            or any(not isinstance(item, str) or not item.strip() for item in raw_subquestions)
        ):
            return _fallback("ROUTE_INVALID", "模型任务简报字段不合法，回退关键词路由")
        subquestions = [item.strip()[:200] for item in raw_subquestions[:5]]
        route = {
            "scene": scene,
            "route_source": "llm",
            "confidence": confidence,
            "rationale": rationale.strip()[:500],
            "task_brief": {
                "focus": focus.strip()[:300],
                "subquestions": subquestions,
                "assignments": assignments,
            },
            "fallback_reason": None,
        }
        state["route"] = route
        return route

    @staticmethod
    def _clean_subquestions(raw: Any, *, limit: int = 5) -> list[str] | None:
        if not isinstance(raw, list) or len(raw) > limit:
            return None
        cleaned: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item.strip() or len(item.strip()) > 200:
                return None
            cleaned.append(item.strip())
        return cleaned

    @staticmethod
    def _clean_queries(raw: Any) -> list[str] | None:
        if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
            return None
        cleaned: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item.strip() or len(item.strip()) > 200:
                return None
            value = item.strip()
            if value not in cleaned:
                cleaned.append(value)
        return cleaned or None

    @staticmethod
    def _clean_tools(raw: Any) -> list[str] | None:
        allowed = set(A02_ALLOWED_TOOLS)
        if not isinstance(raw, list) or not 1 <= len(raw) <= 5:
            return None
        cleaned: list[str] = []
        for item in raw:
            if not isinstance(item, str) or item not in allowed:
                return None
            if item not in cleaned:
                cleaned.append(item)
        return cleaned or None

    def _plan_evidence_queries(
        self, state: dict[str, Any], request: AnalysisRequest, base_query: str,
    ) -> dict[str, Any]:
        """A02 live query planner; always returns a constrained, whitelist-only plan."""
        route = state.get("route") or {}
        brief = route.get("task_brief") or {}
        fallback_subquestions = [
            str(s)[:200] for s in (brief.get("subquestions") or [])
            if isinstance(s, str) and str(s).strip()
        ][:5]
        fallback_query = str(base_query or "补货策略").strip()[:200] or "补货策略"
        fallback = {
            "stage": "initial",
            "source": "rule_fallback" if state["mode"] == "live" else "rule",
            "subquestions": fallback_subquestions,
            "queries": [fallback_query],
            "tools": ["agentic_retrieve"],
        }
        if state["mode"] != "live":
            return fallback
        context = {
            "question": request.question,
            "scene": request.scene,
            "warehouse_id": request.warehouse_id,
            "sku_ids": list(request.sku_ids),
            "focus": str(brief.get("focus") or "")[:300],
            "task_subquestions": fallback_subquestions,
            "base_query": fallback_query,
            "allowed_tools": list(A02_ALLOWED_TOOLS),
        }
        try:
            response = self._call_model(
                state, "A02", "a02_query_plan",
                build_model_messages("a02_query_plan", context),
                response_schema=A02_QUERY_PLAN_SCHEMA,
            )
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            return fallback
        if response.degraded or not isinstance(response.structured, dict):
            return fallback
        output = response.structured
        subquestions = self._clean_subquestions(output.get("subquestions"))
        queries = self._clean_queries(output.get("queries"))
        tools = self._clean_tools(output.get("tools"))
        if subquestions is None or queries is None or tools is None:
            state["degraded"] = True
            state["degraded_reason"] = "QUERY_PLAN_INVALID"
            self._mark_model_call_degraded(state, "a02_query_plan", "QUERY_PLAN_INVALID")
            return fallback
        return {
            "stage": "initial",
            "source": "llm" if response.mode == "live" else "rule_fallback",
            "subquestions": subquestions,
            "queries": queries,
            "tools": tools,
        }

    def _build_replan_brief(
        self, state: dict[str, Any], request: AnalysisRequest,
        gaps: list[str], fallback_query: str,
    ) -> dict[str, Any]:
        """A01 controlled replanning: live LLM brief or deterministic fixed fallback."""
        route = state.get("route") or {}
        brief = route.get("task_brief") or {}
        scene = request.scene
        active_codes = list(SCENE_ACTIVE_ROLES.get(scene, ()))
        allowed_roles = [DB_ROLE_BY_CODE[r] for r in active_codes if r != "A01"]
        route_assignments = [
            {"agent_role": item["agent_role"], "task": str(item["task"])[:300]}
            for item in (brief.get("assignments") or [])
            if isinstance(item, dict)
            and item.get("agent_role") in set(allowed_roles)
            and isinstance(item.get("task"), str) and item["task"].strip()
        ]
        default_assignments = route_assignments or [
            {"agent_role": DB_ROLE_BY_CODE[r], "task": _DEFAULT_ROLE_TASK.get(DB_ROLE_BY_CODE[r], "")}
            for r in active_codes if r != "A01"
        ]
        fallback_query_clean = str(fallback_query or "补货策略").strip()[:200] or "补货策略"
        fallback = {
            "focus": (request.question or fallback_query_clean)[:300],
            "subquestions": ["补充知识证据"],
            "queries": [fallback_query_clean],
            "tools": ["agentic_retrieve"],
            "assignments": default_assignments,
            "route_source": "replan_rule_fallback" if state["mode"] == "live" else "replan_rule",
            "model": None,
        }
        if state["mode"] != "live":
            return fallback
        context = {
            "replan_request": True,
            "question": request.question,
            "scene": scene,
            "gaps": list(gaps)[:10],
            "warehouse_id": request.warehouse_id,
            "sku_ids": list(request.sku_ids),
            "fallback_query": fallback_query_clean,
            "allowed_tools": list(A02_ALLOWED_TOOLS),
            "allowed_roles": allowed_roles,
            "task_brief": {
                "focus": str(brief.get("focus") or "")[:300],
                "subquestions": [
                    str(s)[:200] for s in (brief.get("subquestions") or [])[:5]
                    if isinstance(s, str) and str(s).strip()
                ],
                "assignments": default_assignments,
            },
        }
        try:
            response = self._call_model(
                state, "A01", "a01_coordination",
                build_model_messages("a01_coordination", context),
                response_schema=COORDINATOR_REPLAN_RESPONSE_SCHEMA,
            )
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            return fallback
        if response.degraded or not isinstance(response.structured, dict):
            return fallback
        output = response.structured
        focus = output.get("focus")
        subquestions = self._clean_subquestions(output.get("subquestions"))
        queries = self._clean_queries(output.get("queries"))
        tools = self._clean_tools(output.get("tools"))
        raw_assignments = output.get("assignments")
        valid = (
            isinstance(focus, str) and focus.strip() and len(focus.strip()) <= 300
            and subquestions is not None and queries is not None and tools is not None
            and isinstance(raw_assignments, list) and len(raw_assignments) <= 8
        )
        assignments: list[dict[str, str]] = []
        if valid:
            for item in raw_assignments:
                if (
                    not isinstance(item, dict)
                    or item.get("agent_role") not in set(allowed_roles)
                    or not isinstance(item.get("task"), str) or not item["task"].strip()
                ):
                    valid = False
                    break
                assignments.append({
                    "agent_role": item["agent_role"], "task": item["task"].strip()[:300],
                })
        if not valid:
            state["degraded"] = True
            state["degraded_reason"] = "REPLAN_INVALID"
            self._mark_model_call_degraded(state, "a01_coordination", "REPLAN_INVALID")
            return fallback
        return {
            "focus": focus.strip()[:300],
            "subquestions": subquestions,
            "queries": queries,
            "tools": tools,
            "assignments": assignments or default_assignments,
            "route_source": "replan_llm" if response.mode == "live" else "replan_rule_fallback",
            "model": {"mode": response.mode, "model": response.model},
        }
