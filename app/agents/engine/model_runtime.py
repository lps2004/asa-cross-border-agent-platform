# -*- coding: utf-8 -*-
"""模型运行期与调用明细 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
import time
from typing import Any
from app.agents.dag import (
    ANALYSIS_BUDGET,
    ANALYSIS_ROLES,
    DB_ROLE_BY_CODE,
    SCENE_ACTIVE_ROLES,
    build_dag,
    build_replan_dag,
)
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
from app.agents.output_guard import (
    degraded_reason_for_guard,
    validate_agent_insight,
    validate_interpretation,
)
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.intelligence.model_gateway import ModelConfig, ModelGateway, ModelResponse
from app.agents.engine.constants import _DEFAULT_ROLE_TASK


class ModelRuntimeMixin:
    def _gateway(self) -> ModelGateway:
        if self._model_gateway is None:
            self._model_gateway = ModelGateway(
                ModelConfig.from_env(),
                rule_handler=default_rule_handler,
                scripted_handler=default_scripted_handler,
            )
        return self._model_gateway

    def _record_model_call(self, state: dict[str, Any], record: dict[str, Any]) -> None:
        lock = state.get("state_lock")
        if lock is None:
            lock = threading.RLock()
            state["state_lock"] = lock
        with lock:
            state.setdefault("model_calls", []).append(dict(record))

    def _call_model(
        self,
        state: dict[str, Any],
        role_code: str,
        purpose: str,
        messages: list[dict[str, str]],
        *,
        response_schema: dict[str, Any] | None = None,
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        prompt_version: str | None = None,
    ) -> ModelResponse:
        """Single audited entry point for agent model calls (M24)."""
        settings = PURPOSE_MODEL_SETTINGS.get(purpose, {})
        gateway = self._gateway()
        requested_mode = gateway.config.mode
        record: dict[str, Any] = {
            "role_code": role_code,
            "agent_role": DB_ROLE_BY_CODE.get(role_code, role_code.lower()),
            "purpose": purpose,
            "requested_mode": requested_mode,
            "prompt_version": prompt_version or str(settings.get("prompt_version") or "v1"),
        }
        started = time.monotonic()
        try:
            response = gateway.call_with_degradation(
                purpose, messages,
                response_schema=response_schema,
                budget=state.get("budget"),
                timeout_s=timeout_s if timeout_s is not None else settings.get("timeout_s"),
                max_tokens=max_tokens if max_tokens is not None else settings.get("max_tokens"),
            )
        except AppError as exc:
            record.update({
                "mode": requested_mode,
                "model": (
                    gateway.config.model if requested_mode == "live" else f"{requested_mode}-baseline"
                ),
                "attempts": 0,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "degraded": True,
                "degraded_reason": exc.code.value,
                "error_code": exc.code.value,
            })
            self._record_model_call(state, record)
            raise
        record.update({
            "mode": response.mode,
            "model": response.model,
            "attempts": int(response.attempts),
            "latency_ms": int(response.latency_ms),
            "prompt_tokens": int(response.prompt_tokens),
            "completion_tokens": int(response.completion_tokens),
            "total_tokens": int(response.total_tokens),
            "degraded": bool(response.degraded),
            "degraded_reason": response.degraded_reason,
        })
        self._record_model_call(state, record)
        if response.degraded:
            state["degraded"] = True
            state["degraded_reason"] = response.degraded_reason
        lock = state.get("state_lock")
        if lock is None:
            lock = threading.RLock()
            state["state_lock"] = lock
        with lock:
            state["tokens"] = int(state.get("tokens") or 0) + int(response.total_tokens)
        return response

    @staticmethod
    def _model_usage(model_calls: list[dict[str, Any]]) -> dict[str, Any]:
        def _sum(key: str) -> int:
            return sum(int(call.get(key) or 0) for call in model_calls)

        return {
            "total_calls": len(model_calls),
            "live_calls": sum(1 for c in model_calls if c.get("mode") == "live" and not c.get("degraded")),
            "rule_calls": sum(1 for c in model_calls if c.get("mode") == "rule" and not c.get("degraded")),
            "scripted_calls": sum(1 for c in model_calls if c.get("mode") == "scripted" and not c.get("degraded")),
            "degraded_calls": sum(1 for c in model_calls if c.get("degraded")),
            "prompt_tokens": _sum("prompt_tokens"),
            "completion_tokens": _sum("completion_tokens"),
            "total_tokens": _sum("total_tokens"),
            "latency_ms": _sum("latency_ms"),
        }

    def _mark_model_call_degraded(self, state: dict[str, Any], purpose: str, reason: str) -> None:
        lock = state.get("state_lock")
        if lock is None:
            lock = threading.RLock()
            state["state_lock"] = lock
        with lock:
            for call in reversed(state.get("model_calls") or []):
                if call.get("purpose") == purpose and not call.get("degraded"):
                    call["degraded"] = True
                    call["degraded_reason"] = reason
                    break

    @staticmethod
    def _latest_detail(state: dict[str, Any], scene: str) -> dict[str, Any] | None:
        for rec in reversed(state.get("artifacts") or []):
            if rec.get("kind") != "ANALYSIS_DETAIL":
                continue
            payload = rec.get("payload") or {}
            if payload.get("scene") == scene:
                return payload
        return None

    def _run_synthesis_model(
        self,
        state: dict[str, Any],
        *,
        scene: str,
        base_summary: str,
        model_context: dict[str, Any],
        grounding_sources: dict[str, Any],
        allowed_citations: set[str],
        knowledge_has_evidence: bool | None = None,
        allowed_entities: set[str] | None = None,
        rule_context: dict[str, Any] | None = None,
        live_extra: dict[str, Any] | None = None,
        revision: int = 0,
        role_code: str = "A07",
        purpose: str = "a07_synthesis",
    ) -> tuple[str, dict[str, Any] | None]:
        """Run A07 summary in rule/scripted baseline or structured interpretation in live mode."""
        if state["mode"] != "live":
            try:
                response = self._call_model(
                    state, role_code, purpose, build_model_messages(purpose, model_context),
                    response_schema=SUMMARY_RESPONSE_SCHEMA,
                )
                summary = response.structured["summary"].strip() if response.structured else base_summary
                return summary, None
            except AppError as exc:
                if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                    raise
                state["degraded"] = True
                state["degraded_reason"] = exc.code.value
                return base_summary, None

        live_context = dict(model_context)
        if live_extra:
            live_context.update(live_extra)
        live_context["response_format"] = "interpretation_v1"
        live_context["scene"] = scene
        live_context["knowledge_has_evidence"] = knowledge_has_evidence
        try:
            response = self._call_model(
                state, role_code, purpose, build_model_messages(purpose, live_context),
                response_schema=interpretation_response_schema(scene),
            )
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            return base_summary, None
        if response.degraded or not isinstance(response.structured, dict):
            return base_summary, None
        structured = dict(response.structured)
        raw_summary = str(structured.get("summary") or "").strip()[:1200] or base_summary
        if scene == "KNOWLEDGE":
            # KNOWLEDGE 专用字段在共享 schema 中非必填；模型漏填时用同一份已由模型生成的
            # summary / key_points 引用补全，再交给下方同一套 grounding 守卫校验。
            if not isinstance(structured.get("answer"), str) or not structured["answer"].strip():
                structured["answer"] = raw_summary
            if "used_citations" not in structured:
                refs: list[str] = []
                for point in structured.get("key_points") or []:
                    if isinstance(point, dict):
                        for ref in point.get("evidence_refs") or []:
                            if isinstance(ref, str) and ref not in refs:
                                refs.append(ref)
                structured["used_citations"] = refs[:2]
        summary = raw_summary
        interpretation: dict[str, Any] = {
            "schema_version": 1,
            "scene": scene,
            "headline": str(structured.get("headline") or "").strip(),
            "summary": summary,
            "key_points": list(structured.get("key_points") or []),
            "decision_cards": list(structured.get("decision_cards") or []),
            "caveats": list(structured.get("caveats") or []),
            "model": {
                "purpose": purpose,
                "mode": response.mode,
                "model": response.model,
                "revision": int(revision),
            },
        }
        for key in ("recommendations", "answer", "used_citations"):
            if key in structured:
                interpretation[key] = structured[key]
        ok, issues = validate_interpretation(
            interpretation,
            scene=scene,
            allowed_citations=allowed_citations,
            grounding_sources=grounding_sources,
            knowledge_has_evidence=knowledge_has_evidence,
            allowed_entities=allowed_entities,
            rule_context=rule_context,
        )
        if not ok:
            reason = degraded_reason_for_guard(issues)
            state["degraded"] = True
            state["degraded_reason"] = reason
            self._mark_model_call_degraded(state, purpose, reason)
            return base_summary, None
        return summary, interpretation

    @staticmethod
    def _clean_citations(citations: Any, *, limit: int = 30) -> list[str]:
        cleaned: list[str] = []
        for raw in citations or []:
            if not isinstance(raw, str):
                continue
            value = raw.strip()[:160]
            if value and value not in cleaned:
                cleaned.append(value)
            if len(cleaned) >= limit:
                break
        return cleaned

    def _latest_domain_insights(self, state: dict[str, Any], scene: str | None = None) -> list[dict[str, Any]]:
        lock = state.get("state_lock")
        if lock is None:
            lock = threading.RLock()
            state["state_lock"] = lock
        with lock:
            records = list(state.get("artifacts") or [])
        insights: list[dict[str, Any]] = []
        for rec in records:
            if rec.get("kind") != "AGENT_INSIGHT":
                continue
            payload = rec.get("payload") or {}
            if scene is not None and payload.get("scene") != scene:
                continue
            insight = dict(payload)
            insight["artifact_id"] = rec.get("artifact_id")
            insights.append(insight)
        order = {"A03": 0, "A04": 1, "A05": 2, "A06": 3}
        insights.sort(key=lambda item: (order.get(str(item.get("role_code")), 9), str(item.get("artifact_id") or "")))
        return insights

    def _synthesis_domain_insights(self, state: dict[str, Any], scene: str) -> list[dict[str, Any]]:
        return [{
            "role_code": item.get("role_code"),
            "domain": item.get("domain"),
            "headline": item.get("headline"),
            "key_points": item.get("key_points") or [],
            "risks": item.get("risks") or [],
            "recommendations": item.get("recommendations") or [],
            "degraded": bool(item.get("degraded")),
        } for item in self._latest_domain_insights(state, scene)]

    @staticmethod
    def _fallback_insight_payload(
        *, role_code: str, domain: str, scene: str, base_summary: str, citations: list[str],
        purpose: str, degraded_reason: str, model: str = "rule-fallback",
    ) -> dict[str, Any]:
        summary = str(base_summary or "").strip()[:300] or "规则结果已生成，详见本域规则摘要。"
        refs = list(citations[:1]) or [f"snapshot:{scene.lower()}:supply"[:160]]
        return {
            "schema_version": 1,
            "scene": scene,
            "domain": domain,
            "role_code": role_code,
            "headline": f"{role_code} 规则洞察"[:120],
            "key_points": [{"text": summary, "evidence_refs": refs[:1]}],
            "risks": [],
            "recommendations": [],
            "evidence_refs": refs[:1],
            "degraded": True,
            "degraded_reason": str(degraded_reason or "MODEL_FALLBACK")[:64],
            "model": {
                "purpose": purpose,
                "mode": "rule_fallback",
                "model": str(model or "rule-fallback")[:160],
            },
        }

    def _run_domain_insight(
        self,
        state: dict[str, Any],
        *,
        role_code: str,
        domain: str,
        scene: str,
        base_summary: str,
        rule_result: dict[str, Any],
        citations: Any,
        analysis_detail: dict[str, Any] | None = None,
        proposal_artifact_id: str = "",
    ) -> dict[str, Any] | None:
        """Generate and persist one domain Agent insight (A03-A06) in live mode only."""
        if state["mode"] != "live":
            return None
        request = state["request"]
        role_name = DB_ROLE_BY_CODE.get(role_code, role_code.lower())
        purpose = f"{role_code.lower()}_domain_insight"
        allowed_citations = self._clean_citations(citations, limit=60)
        prompt_citations = allowed_citations[:20]
        if not prompt_citations:
            prompt_citations = [f"snapshot:{state['snapshot']['snapshot_id']}:supply"[:160]]
            allowed_citations = list(prompt_citations)
        route = state.get("route") or {}
        brief = route.get("task_brief") or {}
        role_task = _DEFAULT_ROLE_TASK.get(role_name, "")
        for item in brief.get("assignments") or []:
            if isinstance(item, dict) and item.get("agent_role") == role_name and item.get("task"):
                role_task = str(item["task"])
                break
        context = {
            "role_code": role_code,
            "agent_role": role_name,
            "domain": domain,
            "scene": scene,
            "focus": str(brief.get("focus") or "")[:300],
            "subquestions": [
                str(s)[:200] for s in (brief.get("subquestions") or [])[:5]
                if isinstance(s, str) and str(s).strip()
            ],
            "role_task": role_task[:300],
            "base_summary": str(base_summary or "")[:1200],
            "rule_result": rule_result,
            "analysis_detail": analysis_detail,
            "citations": prompt_citations,
        }
        grounding_sources = {
            "base_summary": base_summary,
            "rule_result": rule_result,
            "analysis_detail": analysis_detail,
            "citations": allowed_citations,
        }
        fallback_reason = "MODEL_FALLBACK"
        fallback_model = "rule-fallback"
        try:
            response = self._call_model(
                state, role_code, purpose,
                build_model_messages(purpose, context),
                response_schema=AGENT_INSIGHT_RESPONSE_SCHEMA,
            )
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            payload = self._fallback_insight_payload(
                role_code=role_code, domain=domain, scene=scene,
                base_summary=base_summary, citations=allowed_citations,
                purpose=purpose, degraded_reason=exc.code.value,
            )
            return self._persist_domain_insight(
                state, payload, role_name=role_name, role_code=role_code,
                domain=domain, scene=scene, proposal_artifact_id=proposal_artifact_id,
            )
        if response.degraded or not isinstance(response.structured, dict) or response.mode != "live":
            fallback_reason = response.degraded_reason or "MODEL_FALLBACK"
            fallback_model = str(response.model or "rule-fallback")
            if not response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = fallback_reason
                self._mark_model_call_degraded(state, purpose, fallback_reason)
            payload = self._fallback_insight_payload(
                role_code=role_code, domain=domain, scene=scene,
                base_summary=base_summary, citations=allowed_citations,
                purpose=purpose, degraded_reason=fallback_reason, model=fallback_model,
            )
            return self._persist_domain_insight(
                state, payload, role_name=role_name, role_code=role_code,
                domain=domain, scene=scene, proposal_artifact_id=proposal_artifact_id,
            )
        structured = response.structured
        payload = {
            "schema_version": 1,
            "scene": scene,
            "domain": domain,
            "role_code": role_code,
            "headline": str(structured.get("headline") or "").strip(),
            "key_points": structured.get("key_points"),
            "risks": structured.get("risks"),
            "recommendations": structured.get("recommendations"),
            "evidence_refs": structured.get("evidence_refs"),
            "degraded": False,
            "degraded_reason": None,
            "model": {"purpose": purpose, "mode": "live", "model": response.model},
        }
        ok, issues = validate_agent_insight(
            payload, allowed_citations=set(allowed_citations), grounding_sources=grounding_sources,
        )
        if not ok:
            reason = degraded_reason_for_guard(issues)
            state["degraded"] = True
            state["degraded_reason"] = reason
            self._mark_model_call_degraded(state, purpose, reason)
            payload = self._fallback_insight_payload(
                role_code=role_code, domain=domain, scene=scene,
                base_summary=base_summary, citations=allowed_citations,
                purpose=purpose, degraded_reason=reason, model=str(response.model or "rule-fallback"),
            )
        return self._persist_domain_insight(
            state, payload, role_name=role_name, role_code=role_code,
            domain=domain, scene=scene, proposal_artifact_id=proposal_artifact_id,
        )

    def _persist_domain_insight(
        self, state: dict[str, Any], payload: dict[str, Any], *,
        role_name: str, role_code: str, domain: str, scene: str,
        proposal_artifact_id: str,
    ) -> dict[str, Any]:
        now = now_db()
        rec = self._persist_artifact(state, "AGENT_INSIGHT", role_name, payload, now)
        self._log_message(
            state, role_name, "synthesis", "domain_result",
            {
                "artifact_id": rec["artifact_id"],
                "insight_artifact_id": rec["artifact_id"],
                "proposal_brief_artifact_id": proposal_artifact_id,
                "scene": scene,
                "domain": domain,
                "role_code": role_code,
                "headline": payload["headline"],
                "degraded": payload["degraded"],
                "degraded_reason": payload["degraded_reason"],
                "model": payload["model"],
            },
            now,
        )
        return payload
