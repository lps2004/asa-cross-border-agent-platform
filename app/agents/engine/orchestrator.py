# -*- coding: utf-8 -*-
"""受控分析编排入口 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
import time
from dataclasses import replace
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
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.agents.engine.constants import _DOMAIN_ROLE_CODE, _DEFAULT_ROLE_TASK


class OrchestratorMixin:
    def run(self, request: AnalysisRequest) -> AnalysisResult:
        self._validate_request(request)
        gateway = self._gateway()
        mode = gateway.config.mode
        if request.mode is not None and request.mode != mode:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "request mode does not match ModelGateway mode")
        explicit_scene: str | None = None
        if request.scene is not None:
            request = replace(request, scene=route_scene(request.question, request.scene))
            explicit_scene = request.scene
        scope_warehouses = self._authorize(request)
        snapshot = self._latest_snapshot(request.tenant_id, request.env_id)
        started_mono = self.clock()
        started_now = now_db()
        analysis_id = request.analysis_id or make_id(
            "ANL-", request.tenant_id, request.env_id, request.user_id, time.time_ns(),
        )
        budget = request.budget or RunBudget(
            max_tool_calls=ANALYSIS_BUDGET["max_tool_calls"],
            max_model_calls=ANALYSIS_BUDGET["max_model_calls"],
            timeout_s=ANALYSIS_BUDGET["timeout_s"],
            clock=self.clock,
        )
        state: dict[str, Any] = {
            "analysis_id": analysis_id, "request": request, "snapshot": snapshot,
            "scope_warehouses": scope_warehouses, "budget": budget, "mode": mode,
            "msg_seq": 0, "artifact_seq": 0, "artifacts": [], "citation_to_evidence": {},
            "degraded": False, "degraded_reason": None, "tokens": 0, "model_calls": [],
            "state_lock": threading.RLock(), "plan_version": 1, "replans_used": 0,
            "route": None,
        }
        if explicit_scene is not None:
            route_info = self._keyword_route_info(
                request.question, explicit_scene,
                route_source="explicit", confidence=1.0, rationale="显式场景参数优先",
            )
        elif mode == "live" and snapshot is not None:
            route_info = self._route_scene_live(state, request)
        else:
            route_info = self._keyword_route_info(
                request.question, None,
                route_source="rule", confidence=1.0, rationale="关键词规则路由",
            )
        request = replace(request, scene=route_info["scene"])
        state["request"] = request
        state["route"] = route_info
        dag = build_dag(request.scene)
        budget_payload = self._budget_payload(state) if snapshot is not None else None
        self._insert_task(
            analysis_id, request, mode, snapshot, started_now, budget_payload=budget_payload,
        )
        if snapshot is None:
            self._update_task(analysis_id, status="BLOCKED", error_code=ErrorCode.DATA_INCOMPLETE.value, finished=True)
            return self._result(analysis_id, "BLOCKED", mode, mode, ErrorCode.DATA_INCOMPLETE.value,
                                None, None, None, 1, None, False, None, "缺少 READY 快照，无法开始分析", [], {}, 0, {})
        node_ids = self._insert_plan_and_nodes(
            analysis_id, dag, started_now, plan_version=1, reason="deterministic_scene_dag",
        )
        current_role = "coordinator"

        def run_domains(active_dag: dict[str, Any], active_node_ids: dict[str, str]) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
            domain_recs: list[dict[str, Any]] = []
            domain_synthesis = request.scene in {"FULFILLMENT", "VOC", "CONTRIBUTION", "JOINT"}
            if domain_synthesis:
                if request.scene == "JOINT":
                    tasks: dict[str, Any] = {}
                    if "A03" in active_dag["active_roles"]:
                        tasks["replenishment"] = (
                            lambda nid=active_node_ids["A03"]: self._run_replenishment(state, nid)
                        )
                    for domain in ("fulfillment", "voc", "contribution"):
                        role_code = _DOMAIN_ROLE_CODE[domain]
                        if role_code in active_dag["active_roles"]:
                            tasks[domain] = (
                                lambda d=domain, nid=active_node_ids[role_code]: self._run_domain(state, nid, d)
                            )
                    parallel_recs = self._scheduler.run(tasks, budget=budget)
                    proposal_rec = parallel_recs.get("replenishment", {"artifact_id": "", "payload": {}})
                    domain_recs = [
                        parallel_recs[d] for d in ("fulfillment", "voc", "contribution") if d in parallel_recs
                    ]
                    proposal_rec = self._run_joint_proposal(state, proposal_rec, domain_recs)
                    return proposal_rec, domain_recs, domain_synthesis
                if "A03" in active_dag["active_roles"]:
                    proposal_rec = self._run_replenishment(state, active_node_ids["A03"])
                else:
                    proposal_rec = {"artifact_id": "", "payload": {}}
                domain = request.scene.lower()
                rec = self._run_domain(state, active_node_ids[_DOMAIN_ROLE_CODE[domain]], domain)
                domain_recs.append(rec)
                return rec, domain_recs, domain_synthesis
            if "A03" in active_dag["active_roles"]:
                if request.scene == "COMPETITOR_DIFF":
                    proposal_rec = self._run_competitor_diff(state, active_node_ids["A03"])
                elif request.scene == "PRODUCT_SELECTION":
                    proposal_rec = self._run_product_selection(state, active_node_ids["A03"])
                elif request.scene == "REPLENISHMENT_PLAN":
                    proposal_rec = self._run_replenishment_plan(state, active_node_ids["A03"])
                else:
                    proposal_rec = self._run_replenishment(state, active_node_ids["A03"])
            else:
                placeholder_payload = {
                    "action": "replenishment", "domain": "supply",
                    "target": {"warehouse_id": request.warehouse_id, "sku_ids": []},
                    "params": {"suggestions": [], "total_cost_cents": 0, "budget_cents": 1,
                               "budget_ok": True, "policy_version": "SP-2026-12-v1"},
                    "calc_id": "CALC-KNOWLEDGE", "policy_version": "SP-2026-12-v1",
                    "snapshot_version": int(snapshot["version"]), "snapshot_hash": snapshot["hash"],
                    "expected_payload_hash": "0" * 64, "evidence_refs": [],
                }
                proposal_rec = self._persist_artifact(
                    state, "PROPOSAL_BRIEF", "synthesis", placeholder_payload, now_db(),
                )
            return proposal_rec, domain_recs, domain_synthesis

        try:
            # A01 coordinator: plan v1 + typed assignments
            self._start_node(analysis_id, node_ids["A01"], now_db())
            state["current_node_role"] = "coordinator"
            assignment = {
                "plan_version": 1, "scene": request.scene, "question": request.question,
                "warehouse_id": request.warehouse_id, "sku_ids": list(request.sku_ids),
            }
            task_by_role: dict[str, str] = {}
            if state["mode"] == "live":
                route_info = state.get("route") or {}
                brief = route_info.get("task_brief") or {}
                task_by_role = {
                    item["agent_role"]: item["task"]
                    for item in (brief.get("assignments") or [])
                    if isinstance(item, dict) and item.get("agent_role") and item.get("task")
                }
                assignment.update({
                    "route_source": route_info.get("route_source"),
                    "route_confidence": route_info.get("confidence"),
                    "route_rationale": route_info.get("rationale") or "",
                    "route_fallback_reason": route_info.get("fallback_reason"),
                    "focus": brief.get("focus") or "",
                    "subquestions": list(brief.get("subquestions") or []),
                })

            def _assignment_for(role: str) -> dict[str, Any]:
                msg = dict(assignment)
                if state["mode"] == "live":
                    msg["role_task"] = task_by_role.get(role, _DEFAULT_ROLE_TASK.get(role, ""))
                return msg

            self._log_message(state, "coordinator", "evidence", "task_assignment", _assignment_for("evidence"), now_db())
            for node in dag["nodes"]:
                if node["status"] == "PENDING" and node["role_code"] in {"A03", "A04", "A05", "A06"}:
                    self._log_message(
                        state, "coordinator", node["agent_role"], "task_assignment",
                        _assignment_for(node["agent_role"]), now_db(),
                    )
            if state["mode"] == "live":
                for role in ("synthesis", "review"):
                    self._log_message(
                        state, "coordinator", role, "task_assignment", _assignment_for(role), now_db(),
                    )
            for node in dag["nodes"]:
                if node["status"] == "SKIPPED":
                    self._log_message(
                        state, "coordinator", node["agent_role"], "task_skipped",
                        {"skip_reason": node["skip_reason"]}, now_db(),
                    )
            self._finish_node(node_ids["A01"], result_digest=sha256_hex(canonical_json(dag)))
            self._update_task(analysis_id, status="RUNNING", budget_payload=self._budget_payload(state))

            # A02 evidence
            current_role = "evidence"
            bundle_rec = self._run_evidence(state, node_ids["A02"])
            gaps = list(bundle_rec["payload"].get("gaps") or [])
            if gaps:
                if state["replans_used"] >= ANALYSIS_BUDGET["max_replans"]:
                    raise AppError(ErrorCode.EVIDENCE_INSUFFICIENT, "evidence gaps remain after one replan")
                state["replans_used"] += 1
                new_dag = build_replan_dag(
                    request.scene, previous_version=1, reason="evidence_gap_replan",
                )
                state["plan_version"] = 2
                now = now_db()
                new_node_ids = self._insert_plan_and_nodes(
                    analysis_id, new_dag, now, plan_version=2, reason="evidence_gap_replan",
                )
                self._start_node(analysis_id, new_node_ids["A01"], now)
                self._log_message(
                    state, "coordinator", "evidence", "replan_request",
                    {"plan_version": 2, "from_plan_version": 1, "gaps": gaps, "reason": "evidence_gap"},
                    now,
                )
                fallback_query = f"补货策略 安全库存 提前期 预算 {request.warehouse_id}"
                replan_brief = self._build_replan_brief(state, request, gaps, fallback_query)
                self._log_message(
                    state, "coordinator", "evidence", "replan_plan",
                    {
                        "plan_version": 2, "reason": "evidence_gap_replan",
                        "subquestions": replan_brief["subquestions"],
                        "gaps": gaps,
                        "focus": replan_brief["focus"],
                        "queries": replan_brief["queries"],
                        "tools": replan_brief["tools"],
                        "assignments": replan_brief["assignments"],
                        "route_source": replan_brief["route_source"],
                        "model": replan_brief["model"],
                    },
                    now,
                )
                assignment2 = dict(assignment, plan_version=2, replan_reason="evidence_gap_replan")
                if state["mode"] == "live":
                    assignment2.update({
                        "route_source": replan_brief["route_source"],
                        "focus": replan_brief["focus"],
                        "subquestions": replan_brief["subquestions"],
                        "queries": replan_brief["queries"],
                        "tools": replan_brief["tools"],
                        "assignments": replan_brief["assignments"],
                    })
                    self._log_message(
                        state, "coordinator", "evidence", "task_assignment", assignment2, now,
                    )
                for node in new_dag["nodes"]:
                    if node["status"] == "PENDING" and node["role_code"] in {"A03", "A04", "A05", "A06"}:
                        self._log_message(
                            state, "coordinator", node["agent_role"], "task_assignment", assignment2, now,
                        )
                if state["mode"] == "live":
                    for role in ("synthesis", "review"):
                        self._log_message(
                            state, "coordinator", role, "task_assignment", assignment2, now,
                        )
                for node in new_dag["nodes"]:
                    if node["status"] == "SKIPPED":
                        self._log_message(
                            state, "coordinator", node["agent_role"], "task_skipped",
                            {"skip_reason": node["skip_reason"]}, now,
                        )
                self._finish_node(new_node_ids["A01"], result_digest=sha256_hex(canonical_json(new_dag)))
                node_ids = new_node_ids
                dag = new_dag
                replan_query_plan = {
                    "stage": "replan",
                    "source": replan_brief["route_source"],
                    "subquestions": replan_brief["subquestions"],
                    "queries": replan_brief["queries"],
                    "tools": replan_brief["tools"],
                }
                bundle_rec = self._run_evidence(
                    state, node_ids["A02"],
                    knowledge_query_override=replan_brief["queries"][0],
                    query_plan_override=replan_query_plan,
                )
                if bundle_rec["payload"].get("gaps"):
                    raise AppError(ErrorCode.EVIDENCE_INSUFFICIENT, "evidence gaps remain after one replan")

            # A03–A06 domain phase (JOINT runs <=2 domains in parallel)
            current_role = "replenishment"
            proposal_rec, domain_recs, domain_synthesis = run_domains(dag, node_ids)

            # A07 synthesis + A08 review (REVISE <= 1)
            current_role = "synthesis"
            def synthesize(rev: int, note_items: list[dict[str, Any]]) -> dict[str, Any]:
                if request.scene == "COMPETITOR_DIFF":
                    return self._run_competitor_diff_synthesis(
                        state, node_ids["A07"], bundle_rec, proposal_rec,
                        revision=rev, notes=note_items,
                    )
                if request.scene == "PRODUCT_SELECTION":
                    return self._run_product_selection_synthesis(
                        state, node_ids["A07"], bundle_rec, proposal_rec,
                        revision=rev, notes=note_items,
                    )
                if request.scene == "REPLENISHMENT_PLAN":
                    return self._run_replenishment_plan_synthesis(
                        state, node_ids["A07"], bundle_rec, proposal_rec,
                        revision=rev, notes=note_items,
                    )
                if domain_synthesis:
                    return self._run_domain_synthesis(
                        state, node_ids["A07"], bundle_rec, proposal_rec, domain_recs,
                        revision=rev, notes=note_items,
                    )
                return self._run_synthesis(
                    state, node_ids["A07"], bundle_rec, proposal_rec, revision=rev, notes=note_items,
                )

            report_rec = synthesize(0, [])
            revision = 0
            while True:
                current_role = "review"
                verdict_rec, verdict = self._run_review(
                    state, node_ids["A08"], report_rec, bundle_rec, proposal_rec,
                    revision=revision, can_revise=(revision == 0),
                )
                report_id = make_id("RPT-", analysis_id, state.get("plan_version", 1))
                if verdict == "REVISE":
                    revision += 1
                    self._log_message(
                        state, "review", "synthesis", "review_revise",
                        {"issues": verdict_rec["payload"]["issues"], "revision": revision}, now_db(),
                    )
                    current_role = "synthesis"
                    report_rec = synthesize(revision, verdict_rec["payload"]["issues"])
                    continue
                if verdict == "PASS":
                    self._set_report_status(report_id, "FINAL", now_db())
                    status = "DEGRADED" if state["degraded"] else "COMPLETED"
                    error_code = state["degraded_reason"] if state["degraded"] else None
                    self._update_task(
                        analysis_id, status=status, error_code=error_code, report_id=report_id,
                        finished=True, budget_payload=self._budget_payload(state),
                        plan_version=int(state.get("plan_version", 1)),
                    )
                    return self._build_result(state, status, error_code, report_id, "PASS", report_rec)
                # INSUFFICIENT / hard failure
                self._set_report_status(report_id, "INSUFFICIENT", now_db())
                issue_codes = {i.get("code") for i in verdict_rec["payload"]["issues"]}
                error_code = (
                    ErrorCode.REVIEW_REJECTED.value
                    if "REVISE_LIMIT_REACHED" in issue_codes
                    else ErrorCode.EVIDENCE_INSUFFICIENT.value
                )
                self._update_task(
                    analysis_id, status="BLOCKED", error_code=error_code, report_id=report_id,
                    finished=True, budget_payload=self._budget_payload(state),
                    plan_version=int(state.get("plan_version", 1)),
                )
                return self._build_result(state, "BLOCKED", error_code, report_id, "INSUFFICIENT", report_rec)
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                budget.cancel()
            # Mark every still-running parallel node FAILED; never leave RUNNING rows behind.
            try:
                conn = self._conn()
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE task_nodes SET status='FAILED', error_code=%s, ended_at=%s "
                        "WHERE analysis_id=%s AND status='RUNNING'",
                        (exc.code.value, now_db(), analysis_id),
                    )
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            status = "DEGRADED" if exc.code == ErrorCode.BUDGET_EXHAUSTED else "FAILED"
            if exc.code in {
                ErrorCode.DATA_INCOMPLETE, ErrorCode.EVIDENCE_INSUFFICIENT,
                ErrorCode.REVIEW_REJECTED, ErrorCode.OBJECT_NOT_FOUND,
                ErrorCode.GRAPH_NOT_READY, ErrorCode.NO_PATH_FOUND,
                ErrorCode.GRAPH_HOP_LIMIT, ErrorCode.CYPHER_WRITE_FORBIDDEN,
                ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED, ErrorCode.CYPHER_INVALID,
                ErrorCode.CROSS_TENANT_FORBIDDEN, ErrorCode.SNAPSHOT_MISMATCH,
            }:
                status = "BLOCKED"
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                status = "DEGRADED"
            self._update_task(
                analysis_id, status=status, error_code=exc.code.value,
                finished=True, budget_payload=self._budget_payload(state),
                plan_version=int(state.get("plan_version", 1)),
            )
            return self._build_result(state, status, exc.code.value, None, None, {
                "payload": {"summary": f"分析失败：{exc.code.value}"},
            })
