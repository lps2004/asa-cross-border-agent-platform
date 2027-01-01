# -*- coding: utf-8 -*-
"""M3 minimal deterministic multi-agent analysis engine (A01–A08 read-only DAG)."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import replace
from datetime import datetime
from typing import Any

from app.agents.artifacts import validate_artifact
from app.agents.contracts import (
    DEFAULT_AS_OF,
    AnalysisRequest,
    AnalysisResult,
    combine_review_verdict,
    evaluate_hard_checks,
)
from app.agents.dag import ANALYSIS_BUDGET, ANALYSIS_ROLES, DB_ROLE_BY_CODE, build_dag, build_replan_dag
from app.agents.messaging import message_dedup_key, validate_message
from app.agents.scheduler import ParallelDAGScheduler
from app.agents.domain_handlers import DOMAIN_ANALYZERS
from app.agents.scenes import route_scene
from app.agents.model_handlers import (
    REVIEW_RESPONSE_SCHEMA,
    SUMMARY_RESPONSE_SCHEMA,
    build_model_messages,
    default_rule_handler,
    default_scripted_handler,
)
from app.domain.errors import AppError, ErrorCode
from app.domain.ids import is_valid_env_id, is_valid_tenant_id, is_valid_user_id
from app.identity.service import IdentityService
from app.infrastructure.budget import RunBudget
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from app.knowledge import KnowledgeService
from app.query.nl2cypher import NL2CypherService
from app.query.nl2sql import NL2SQLService
from app.tools.gateway import ToolGateway
from app.tools.handlers import build_default_handlers
from app.tools.models import ToolContext
from app.tools.registry import ToolRegistry
from services.supply.service import SupplyService
from services.operations.service import OperationsService

_DOMAIN_ROLE_CODE = {"fulfillment": "A04", "voc": "A05", "contribution": "A06"}


class AnalysisEngine:
    def __init__(
        self,
        *,
        database: str | None = None,
        tool_gateway: ToolGateway | None = None,
        model_gateway: ModelGateway | None = None,
        clock=time.monotonic,
        scheduler: ParallelDAGScheduler | None = None,
    ):
        self.database = database
        self._tool_gateway = tool_gateway
        self._model_gateway = model_gateway
        self.clock = clock
        self._scheduler = scheduler or ParallelDAGScheduler(
            max_parallel=ANALYSIS_BUDGET["max_parallel_domains"],
        )

    # ------------------------------------------------------------------ infra
    def _conn(self):
        return business_connect("intel", self.database, autocommit=True, dict_cursor=True)

    def _gateway(self) -> ModelGateway:
        if self._model_gateway is None:
            self._model_gateway = ModelGateway(
                ModelConfig.from_env(),
                rule_handler=default_rule_handler,
                scripted_handler=default_scripted_handler,
            )
        return self._model_gateway

    def _sibling_database(self, schema_key: str) -> str | None:
        """Map an intel database name (dev/test) to the matching sibling schema DB name."""
        if self.database is None:
            return None
        try:
            from scripts import _env
            topology = _env.schema_topology()
            intel = topology["intel"]
            target = topology[schema_key]
            if self.database == intel.get("test_name"):
                return target.get("test_name")
            if self.database == intel.get("name"):
                return target.get("name")
        except Exception:  # noqa: BLE001
            pass
        return self.database

    def _tools(self) -> ToolGateway:
        if self._tool_gateway is None:
            registry = ToolRegistry(database=self.database)
            handlers = build_default_handlers(
                supply=SupplyService(database=self._sibling_database("supply")),
                trade=TradeServiceProxy(self._sibling_database("trade")),
                knowledge=KnowledgeService(database=self.database),
                nl2sql=NL2SQLService(database=self.database),
                nl2cypher=NL2CypherService(database=self.database),
                operations=OperationsService(
                    supply_database=self._sibling_database("supply"),
                    trade_database=self._sibling_database("trade"),
                ),
            )
            self._tool_gateway = ToolGateway(registry, handlers, audit_database=self.database)
        return self._tool_gateway

    @staticmethod
    def _validate_request(request: AnalysisRequest) -> None:
        if not is_valid_tenant_id(request.tenant_id):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid tenant_id")
        if not is_valid_env_id(request.env_id):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid env_id")
        if not is_valid_user_id(request.user_id):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid user_id")
        if not isinstance(request.question, str) or not request.question.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "question is required")
        if len(request.question) > 1000:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "question too long")
        if not isinstance(request.warehouse_id, str) or not request.warehouse_id.startswith("WH-"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "valid warehouse_id is required")
        if request.analysis_id is not None and len(request.analysis_id) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "analysis_id must be <= 24 chars")

    def _authorize(self, request: AnalysisRequest) -> tuple[str, ...]:
        db = self.database
        identity = IdentityService(database=db)
        principal = identity.load_principal(request.tenant_id, request.user_id)
        if principal is None:
            raise AppError(ErrorCode.UNAUTHORIZED, "tenant/user is not active")
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT env_id FROM environments WHERE env_id=%s AND tenant_id=%s",
                    (request.env_id, request.tenant_id),
                )
                if cur.fetchone() is None:
                    raise AppError(ErrorCode.FORBIDDEN, "environment does not belong to tenant")
        finally:
            conn.close()
        granted = tuple(dict.fromkeys(
            g.warehouse_id for g in principal.grants if getattr(g, "warehouse_id", None)
        ))
        scope = tuple(request.scope_warehouses) if request.scope_warehouses else granted
        for wh in scope:
            if wh not in granted:
                raise AppError(ErrorCode.FORBIDDEN, f"warehouse out of principal scope: {wh}")
        if request.warehouse_id not in scope:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"warehouse {request.warehouse_id} not found in caller scope")
        return tuple(dict.fromkeys(scope))

    def _latest_snapshot(self, tenant_id: str, env_id: str) -> dict[str, Any] | None:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT snapshot_id, version, hash, as_of, status FROM analysis_snapshots "
                    "WHERE tenant_id=%s AND env_id=%s AND status='READY' ORDER BY version DESC LIMIT 1",
                    (tenant_id, env_id),
                )
                row = cur.fetchone()
                return dict(row) if row else None
        finally:
            conn.close()

    # ------------------------------------------------------------- persistence
    def _insert_task(
        self, analysis_id: str, request: AnalysisRequest, mode: str,
        snapshot: dict[str, Any] | None, now: datetime,
    ) -> None:
        budget_json = {
            "limits": dict(ANALYSIS_BUDGET),
            "requested_mode": mode,
            "scene": request.scene,
            "max_replans": ANALYSIS_BUDGET["max_replans"],
        }
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO analysis_tasks "
                    "(analysis_id, tenant_id, env_id, user_id, session_id, run_id, question, status, mode, "
                    " budget_json, plan_version, snapshot_id, report_id, created_at, finished_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,NULL,%s,NULL)",
                    (
                        analysis_id, request.tenant_id, request.env_id, request.user_id,
                        request.session_id, request.run_id, request.question, "PLANNING", mode,
                        canonical_json(budget_json),
                        snapshot["snapshot_id"] if snapshot else None, now,
                    ),
                )
        finally:
            conn.close()

    def _insert_plan_and_nodes(
        self, analysis_id: str, dag: dict[str, Any], now: datetime, *,
        plan_version: int = 1, reason: str = "deterministic_scene_dag",
    ) -> dict[str, str]:
        node_ids: dict[str, str] = {}
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO analysis_plans (analysis_id, plan_version, dag_json, reason, created_at) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (analysis_id, int(plan_version), canonical_json(dag), reason, now),
                )
                for node in dag["nodes"]:
                    role = node["role_code"]
                    node_id = make_id("ND-", analysis_id, plan_version, role)
                    node_ids[role] = node_id
                    cur.execute(
                        "INSERT INTO task_nodes (node_id, analysis_id, plan_version, agent_role, scene, status, "
                        " skip_reason, result_digest, error_code, started_at, ended_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL,NULL)",
                        (
                            node_id, analysis_id, int(plan_version), node["agent_role"], dag["scene"], node["status"],
                            node.get("skip_reason"),
                        ),
                    )
        finally:
            conn.close()
        return node_ids

    def _update_task(self, analysis_id: str, *, status: str, error_code: str | None = None,
                     report_id: str | None = None, finished: bool = False,
                     budget_payload: dict[str, Any] | None = None,
                     plan_version: int | None = None) -> None:
        sets = ["status=%s"]
        params: list[Any] = [status]
        if plan_version is not None:
            sets.append("plan_version=%s")
            params.append(int(plan_version))
        payload: dict[str, Any] = dict(budget_payload or {})
        if error_code is not None:
            payload["error_code"] = error_code
        if payload:
            sets.append("budget_json=%s")
            params.append(canonical_json(payload))
        if report_id is not None:
            sets.append("report_id=%s")
            params.append(report_id)
        if finished:
            sets.append("finished_at=%s")
            params.append(now_db())
        params.append(analysis_id)
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(f"UPDATE analysis_tasks SET {', '.join(sets)} WHERE analysis_id=%s", params)
        finally:
            conn.close()

    def _start_node(self, analysis_id: str, node_id: str, now: datetime) -> None:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE task_nodes SET status='RUNNING', started_at=COALESCE(started_at,%s), ended_at=NULL, "
                    "error_code=NULL WHERE node_id=%s",
                    (now, node_id),
                )
        finally:
            conn.close()

    def _finish_node(self, node_id: str, *, status: str = "COMPLETED", result_digest: str | None = None,
                     error_code: str | None = None) -> None:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE task_nodes SET status=%s, result_digest=%s, error_code=%s, ended_at=%s WHERE node_id=%s",
                    (status, result_digest, error_code, now_db(), node_id),
                )
        finally:
            conn.close()

    def _log_message(self, state: dict[str, Any], from_role: str, to_role: str, msg_type: str,
                     payload: dict[str, Any], now: datetime) -> str:
        lock = state.setdefault("state_lock", threading.RLock())
        with lock:
            state["msg_seq"] += 1
            seq = state["msg_seq"]
        plan_version = int(state.get("plan_version", 1))
        message = validate_message({
            "analysis_id": state["analysis_id"], "plan_version": plan_version, "seq": seq,
            "from_role": from_role, "to_role": to_role, "message_type": msg_type, "payload": payload,
        })
        msg_id = make_id("MSG-", state["analysis_id"], plan_version, seq, from_role, to_role, msg_type)
        dedup = message_dedup_key(
            state["analysis_id"], plan_version, seq, from_role, to_role, msg_type,
        )
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO agent_messages (msg_id, analysis_id, plan_version, seq, from_role, to_role, "
                    " message_type, payload_json, dedup_key, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        msg_id, message["analysis_id"], plan_version, seq, from_role, to_role, msg_type,
                        canonical_json(payload), dedup, now,
                    ),
                )
        finally:
            conn.close()
        return msg_id

    def _persist_artifact(self, state: dict[str, Any], kind: str, producer_role: str,
                          payload: dict[str, Any], now: datetime) -> dict[str, Any]:
        validate_artifact(kind, payload)
        lock = state.setdefault("state_lock", threading.RLock())
        with lock:
            state["artifact_seq"] += 1
            artifact_seq = state["artifact_seq"]
        artifact_id = make_id(
            "ART-", state["analysis_id"], state.get("plan_version", 1), kind, producer_role, artifact_seq,
        )
        digest = sha256_hex(canonical_json(payload))
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO agent_artifacts (artifact_id, analysis_id, plan_version, kind, producer_role, "
                    " payload_json, digest, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (artifact_id, state["analysis_id"], int(state.get("plan_version", 1)), kind, producer_role,
                     canonical_json(payload), digest, now),
                )
        finally:
            conn.close()
        record = {
            "artifact_id": artifact_id, "kind": kind, "producer_role": producer_role,
            "payload": payload, "digest": digest,
        }
        with lock:
            state["artifacts"].append(record)
        return record

    def _persist_evidence_refs(
        self, state: dict[str, Any], owner_type: str, owner_id: str,
        items: list[dict[str, Any]], now: datetime,
    ) -> dict[str, str]:
        mapping: dict[str, str] = {}
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                for idx, item in enumerate(items, start=1):
                    if not isinstance(item, dict):
                        continue
                    citation = item["citation"]
                    evidence_id = make_id("EV-", state["analysis_id"], owner_id, idx, citation)
                    source_type = item["type"]
                    if source_type not in {"METRIC", "KNOWLEDGE", "SQL", "GRAPH"}:
                        source_type = "METRIC"
                    cur.execute(
                        "INSERT INTO evidence_refs (evidence_id, analysis_id, owner_type, owner_id, source_type, "
                        " source_id, source_version, excerpt, valid, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,1,%s)",
                        (
                            evidence_id, state["analysis_id"], owner_type, owner_id, source_type,
                            str(item["source_id"])[:120], str(item["source_version"])[:64],
                            str(item.get("summary") or "")[:500], now,
                        ),
                    )
                    mapping.setdefault(citation, evidence_id)
        finally:
            conn.close()
        return mapping

    def _upsert_report(self, state: dict[str, Any], report_payload: dict[str, Any],
                       snapshot_id: str, now: datetime,
                       graph_fact_citations: list[str] | None = None,
                       knowledge_fact_citations: list[str] | None = None) -> str:
        report_id = make_id("RPT-", state["analysis_id"], state.get("plan_version", 1))
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT report_id FROM analysis_reports WHERE report_id=%s", (report_id,))
                exists = cur.fetchone() is not None
                if exists:
                    cur.execute(
                        "UPDATE analysis_reports SET summary=%s, status='DRAFT', updated_at=%s WHERE report_id=%s",
                        (report_payload["summary"], now, report_id),
                    )
                    cur.execute("DELETE FROM report_claims WHERE report_id=%s", (report_id,))
                else:
                    cur.execute(
                        "INSERT INTO analysis_reports (report_id, analysis_id, snapshot_id, status, summary, "
                        " created_at, updated_at) VALUES (%s,%s,%s,'DRAFT',%s,%s,%s)",
                        (report_id, state["analysis_id"], snapshot_id, report_payload["summary"], now, now),
                    )
                seq = 0
                citation_to_ev = state.get("citation_to_evidence", {})
                all_ev = list(dict.fromkeys(citation_to_ev.values()))[:5]

                def insert_claim(claim_type: str, text: str, evidence_ids: list[str]) -> None:
                    nonlocal seq
                    seq += 1
                    claim_id = make_id("CLM-", report_id, seq)
                    cur.execute(
                        "INSERT INTO report_claims (claim_id, report_id, seq, claim_type, claim_text, "
                        " evidence_ids_json, scope_json, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            claim_id, report_id, seq, claim_type, text[:2000],
                            canonical_json(evidence_ids[:5]),
                            canonical_json({
                                "tenant_id": report_payload["scope"]["tenant_id"],
                                "env_id": report_payload["scope"]["env_id"],
                                "warehouse_id": report_payload["scope"]["warehouse_id"],
                            }),
                            now,
                        ),
                    )

                for finding in report_payload["findings"]:
                    ev = citation_to_ev.get(finding["citation"])
                    if "offer_id" in finding:
                        score_text = "—" if finding.get("score_total") is None else str(finding["score_total"])
                        text = (
                            f"候选 {finding['offer_id']} 档位 {finding['recommendation']}，"
                            f"匹配 {finding.get('matched_sku_id') or '未匹配'}，总分 {score_text}。"
                        )
                    elif "positioning" in finding:
                        code_text = "、".join(str(c) for c in (finding.get("suggestion_codes") or [])) or "无"
                        text = (
                            f"SKU {finding['sku_id']} 竞品差异价格定位 {finding['positioning']}，"
                            f"建议 {code_text}。"
                        )
                    else:
                        text = (
                            f"{finding['sku_id']} 分类 {finding['classification']}，建议补货 {finding['suggested_qty']} 件，"
                            f"运输 {finding['transport']}，预计成本 {finding['est_cost_cents']} 分。"
                        )
                    insert_claim("FACT", text, [ev] if ev else all_ev)
                for metric in report_payload["metrics"]:
                    ev = citation_to_ev.get(metric["citation"])
                    insert_claim(
                        "FACT",
                        f"{metric['metric_key']}={metric['value']} {metric['unit']}。",
                        [ev] if ev else all_ev,
                    )
                if graph_fact_citations is not None:
                    for idx, fact in enumerate(report_payload["facts"]):
                        cite = graph_fact_citations[idx] if idx < len(graph_fact_citations) else ""
                        ev = citation_to_ev.get(cite)
                        insert_claim("FACT", fact, [ev] if ev else all_ev)
                if knowledge_fact_citations is not None:
                    for idx, fact in enumerate(report_payload["facts"]):
                        cite = knowledge_fact_citations[idx] if idx < len(knowledge_fact_citations) else ""
                        ev = citation_to_ev.get(cite)
                        insert_claim("FACT", fact, [ev] if ev else all_ev)
                for hyp in report_payload["hypotheses"]:
                    insert_claim("HYPOTHESIS", hyp, all_ev)
                for limitation in report_payload["limitations"]:
                    insert_claim("LIMITATION", limitation, all_ev)
        finally:
            conn.close()
        return report_id

    def _set_report_status(self, report_id: str, status: str, now: datetime) -> None:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE analysis_reports SET status=%s, updated_at=%s WHERE report_id=%s",
                    (status, now, report_id),
                )
        finally:
            conn.close()

    # -------------------------------------------------------------- run + nodes
    def run(self, request: AnalysisRequest) -> AnalysisResult:
        self._validate_request(request)
        gateway = self._gateway()
        mode = gateway.config.mode
        if request.mode is not None and request.mode != mode:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "request mode does not match ModelGateway mode")
        request = replace(request, scene=route_scene(request.question, request.scene))
        dag = build_dag(request.scene)
        scope_warehouses = self._authorize(request)
        snapshot = self._latest_snapshot(request.tenant_id, request.env_id)
        started_mono = self.clock()
        started_now = now_db()
        analysis_id = request.analysis_id or make_id(
            "ANL-", request.tenant_id, request.env_id, request.user_id, time.time_ns(),
        )
        self._insert_task(analysis_id, request, mode, snapshot, started_now)
        if snapshot is None:
            self._update_task(analysis_id, status="BLOCKED", error_code=ErrorCode.DATA_INCOMPLETE.value, finished=True)
            return self._result(analysis_id, "BLOCKED", mode, mode, ErrorCode.DATA_INCOMPLETE.value,
                                None, None, None, 1, None, False, None, "缺少 READY 快照，无法开始分析", [], {}, 0, {})
        node_ids = self._insert_plan_and_nodes(
            analysis_id, dag, started_now, plan_version=1, reason="deterministic_scene_dag",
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
            "degraded": False, "degraded_reason": None, "tokens": 0,
            "state_lock": threading.RLock(), "plan_version": 1, "replans_used": 0,
        }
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
            self._log_message(state, "coordinator", "evidence", "task_assignment", assignment, now_db())
            for node in dag["nodes"]:
                if node["status"] == "PENDING" and node["role_code"] in {"A03", "A04", "A05", "A06"}:
                    self._log_message(state, "coordinator", node["agent_role"], "task_assignment", assignment, now_db())
            for node in dag["nodes"]:
                if node["status"] == "SKIPPED":
                    self._log_message(
                        state, "coordinator", node["agent_role"], "task_skipped",
                        {"skip_reason": node["skip_reason"]}, now_db(),
                    )
            self._finish_node(node_ids["A01"], result_digest=sha256_hex(canonical_json(dag)))
            self._update_task(analysis_id, status="RUNNING")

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
                self._log_message(
                    state, "coordinator", "evidence", "replan_plan",
                    {"plan_version": 2, "reason": "evidence_gap_replan",
                     "subquestions": ["补充知识证据"], "gaps": gaps},
                    now,
                )
                assignment2 = dict(assignment, plan_version=2, replan_reason="evidence_gap_replan")
                for node in new_dag["nodes"]:
                    if node["status"] == "PENDING" and node["role_code"] in {"A03", "A04", "A05", "A06"}:
                        self._log_message(
                            state, "coordinator", node["agent_role"], "task_assignment", assignment2, now,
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
                fallback_query = f"补货策略 安全库存 提前期 预算 {request.warehouse_id}"
                bundle_rec = self._run_evidence(
                    state, node_ids["A02"], knowledge_query_override=fallback_query,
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

    def _budget_payload(self, state: dict[str, Any]) -> dict[str, Any]:
        return {
            "limits": dict(ANALYSIS_BUDGET),
            "requested_mode": state["mode"],
            "scene": state["request"].scene,
            "used": state["budget"].snapshot(),
            "tokens": state["tokens"],
            "max_replans": ANALYSIS_BUDGET["max_replans"],
            "replans_used": int(state.get("replans_used", 0)),
        }

    def _result(self, analysis_id: str, status: str, mode: str, effective_mode: str,
                error_code: str | None, snapshot_id: str | None, snapshot_hash: str | None,
                report_id: str | None, plan_version: int, verdict: str | None,
                degraded: bool, degraded_reason: str | None, summary: str,
                artifacts: list[dict[str, Any]], nodes: dict[str, str], messages: int,
                usage: dict[str, Any]) -> AnalysisResult:
        return AnalysisResult(
            analysis_id=analysis_id, status=status, mode=mode, effective_mode=effective_mode,
            error_code=error_code, snapshot_id=snapshot_id, snapshot_hash=snapshot_hash,
            report_id=report_id, plan_version=plan_version, verdict=verdict,
            degraded=degraded, degraded_reason=degraded_reason, summary=summary,
            artifacts=artifacts, nodes=nodes, messages=messages, usage=usage,
        )

    def _build_result(self, state: dict[str, Any], status: str, error_code: str | None,
                      report_id: str | None, verdict: str | None,
                      report_rec: dict[str, Any]) -> AnalysisResult:
        analysis_id = state["analysis_id"]
        plan_version = int(state.get("plan_version", 1))
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT agent_role, status FROM task_nodes WHERE analysis_id=%s AND plan_version=%s "
                    "ORDER BY FIELD(agent_role,'coordinator','evidence','replenishment','fulfillment','voc','contribution','synthesis','review')",
                    (analysis_id, plan_version),
                )
                nodes = {row["agent_role"]: row["status"] for row in cur.fetchall()}
                cur.execute("SELECT COUNT(*) AS c FROM agent_messages WHERE analysis_id=%s", (analysis_id,))
                msg_count = int(cur.fetchone()["c"])
        finally:
            conn.close()
        usage = self._budget_payload(state)
        effective_mode = "rule" if state["degraded"] else state["mode"]
        artifacts_out = [
            {"artifact_id": a["artifact_id"], "kind": a["kind"], "producer_role": a["producer_role"], "digest": a["digest"]}
            for a in state["artifacts"]
        ]
        summary = str((report_rec.get("payload") or {}).get("summary") or "")
        return self._result(
            analysis_id, status, state["mode"], effective_mode, error_code,
            state["snapshot"]["snapshot_id"], state["snapshot"]["hash"], report_id, plan_version,
            verdict, state["degraded"], state["degraded_reason"], summary,
            artifacts_out, nodes, msg_count, usage,
        )

    def _tool_ctx(self, state: dict[str, Any], role_code: str) -> ToolContext:
        request = state["request"]
        return ToolContext(
            role_code=role_code, tenant_id=request.tenant_id, env_id=request.env_id,
            user_id=request.user_id, run_id=state["analysis_id"], trace_id=state["analysis_id"],
            scope_warehouses=state["scope_warehouses"], as_of=request.as_of,
            budget=state["budget"],
            metadata={"snapshot_id": state["snapshot"]["snapshot_id"], "analysis_id": state["analysis_id"]},
        )

    def _run_evidence(self, state: dict[str, Any], node_id: str, *,
                      knowledge_query_override: str | None = None) -> dict[str, Any]:
        request = state["request"]
        snapshot = state["snapshot"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "evidence", "task_started",
            {"role": "evidence", "scene": request.scene}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A02")
        items: list[dict[str, Any]] = []
        gaps: list[str] = []
        snap_args: dict[str, Any] = {"warehouse_id": request.warehouse_id}
        if request.sku_ids:
            snap_args["sku_ids"] = list(request.sku_ids)
        snap_res = tools.invoke(ctx, "get_supply_snapshot", snap_args)
        snap_result = snap_res.result
        items.append({
            "type": "METRIC",
            "source_id": f"snapshot:{snapshot['snapshot_id']}",
            "source_version": f"v{snapshot['version']}",
            "citation": f"snapshot:{snapshot['snapshot_id']}:supply",
            "summary": f"{request.warehouse_id} 快照 v{snap_result.get('snapshot_version', snapshot['version'])} 读取成功",
            "payload": {
                "snapshot_version": snap_result.get("snapshot_version"),
                "snapshot_hash": snap_result.get("snapshot_hash"),
                "item_count": len(snap_result.get("items") or []),
                "policy_version": snap_result.get("policy_version"),
                "tool_citations": list(snap_res.citations),
            },
        })
        knowledge_query = (
            knowledge_query_override
            or request.knowledge_query
            or (request.question if request.scene == "GRAPH"
                else f"补货策略 安全库存 提前期 预算 {request.warehouse_id}")
        )
        kb_enabled = (
            request.scene != "COMPETITOR_DIFF"
            or bool(knowledge_query_override or request.knowledge_query)
        )
        if kb_enabled:
            kb_res = tools.invoke(ctx, "agentic_retrieve", {"query": knowledge_query, "max_rounds": 2, "top_k": 3})
            hits = kb_res.result.get("hits") or []
            if not hits and request.scene != "GRAPH":
                gaps.append("KNOWLEDGE_NO_HIT")
            for hit in hits[:3]:
                items.append({
                    "type": "KNOWLEDGE",
                    "source_id": str(hit["chunk_id"]),
                    "source_version": f"v{hit['version']}",
                    "citation": str(hit["citation"]),
                    "summary": str(hit["text"])[:200],
                    "payload": {"doc_id": hit["doc_id"], "version": int(hit["version"]), "score": hit.get("score")},
                })
        if request.scene != "COMPETITOR_DIFF":
            sql_res = tools.invoke(ctx, "nl2sql", {"question": "查询 inventory_available_total"})
            sql_data = sql_res.result
            rows = sql_data.get("rows") or []
            sql_citation = (sql_res.citations or ("sql:lineage:inventory_available_total",))[0]
            if not rows:
                gaps.append("METRIC_NO_ROWS")
            items.append({
                "type": "SQL",
                "source_id": "nl2sql:inventory_available_total",
                "source_version": "v1",
                "citation": sql_citation,
                "summary": f"库存可用总数指标查询返回 {len(rows)} 行",
                "payload": {"rows": rows, "lineage": sql_data.get("lineage") or {}},
            })
        if request.scene in {"PRODUCT_SELECTION", "COMPETITOR_DIFF"}:
            market_tool = "competitor_diff" if request.scene == "COMPETITOR_DIFF" else "selection_candidates"
            market_res = tools.invoke(
                ctx, market_tool,
                {"warehouse_id": request.warehouse_id, "window_days": 30},
            )
            market_data = market_res.result
            market_snapshot = market_data.get("snapshot") or {}
            market_id = str(market_snapshot.get("snapshot_id") or "")
            market_citation = f"market_snapshot:{market_id}:as_of"
            if market_citation not in market_res.citations:
                market_citation = next(iter(market_res.citations), market_citation)
            market_payload = {
                "market_snapshot_id": market_id,
                "market_as_of": market_snapshot.get("as_of"),
                "source_type": market_snapshot.get("source_type"),
                "is_demo": bool(market_snapshot.get("is_demo")),
                "tool_citations": list(market_res.citations),
            }
            if request.scene == "COMPETITOR_DIFF":
                market_payload["own_profile_snapshot_id"] = market_snapshot.get("own_profile_snapshot_id")
                market_payload["own_profile_as_of"] = market_snapshot.get("own_profile_as_of")
            items.append({
                "type": "METRIC",
                "source_id": f"market:{market_id}"[:120],
                "source_version": str(market_snapshot.get("as_of") or "v1")[:64],
                "citation": str(market_citation)[:160],
                "summary": (
                    f"演示市场快照 {market_id}，截至 {market_snapshot.get('as_of')}，"
                    + ("合成演示竞品/卖点非真实抓取" if request.scene == "COMPETITOR_DIFF" else "合成演示非真实抓取")
                )[:500],
                "payload": market_payload,
            })
        if request.scene == "GRAPH":
            graph_res = tools.invoke(ctx, "nl2cypher", {"question": request.question})
            graph_data = graph_res.result
            for path in graph_data.get("paths") or []:
                ids = " -> ".join(str(n.get("id")) for n in path.get("nodes") or [])
                items.append({
                    "type": "GRAPH",
                    "source_id": str(path["citation"]),
                    "source_version": f"v{snapshot['version']}",
                    "citation": str(path["citation"]),
                    "summary": f"图路径（{path.get('hops', 0)} 跳）：{ids}"[:500],
                    "payload": {
                        "path": path, "plan": graph_data.get("plan"),
                        "lineage": graph_data.get("lineage") or {},
                        "tool_citations": list(graph_res.citations),
                    },
                })
        bundle = {
            "items": items,
            "gaps": gaps,
            "quality": {
                "snapshot_id": snapshot["snapshot_id"],
                "snapshot_hash": (
                    str(snap_result.get("snapshot_hash") or snapshot["hash"])
                    if request.scene in {"PRODUCT_SELECTION", "COMPETITOR_DIFF"} else snapshot["hash"]
                ),
                "status": "READY",
            },
        }
        rec = self._persist_artifact(state, "EVIDENCE_BUNDLE", "evidence", bundle, now)
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, items, now)
        state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "evidence", "synthesis", "evidence_ready",
            {"artifact_id": rec["artifact_id"], "evidence_count": len(items), "gaps": gaps}, now,
        )
        return rec

    def _run_replenishment(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started", {"role": "replenishment"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args: dict[str, Any] = {"warehouse_id": request.warehouse_id}
        if request.sku_ids:
            args["sku_ids"] = list(request.sku_ids)
        res = tools.invoke(ctx, "plan_replenishment", args)
        plan = res.result
        suggestions = [
            {
                "sku_id": s["sku_id"], "classification": s["classification"],
                "suggested_qty": int(s["suggested_qty"]), "transport": s["transport"],
                "est_cost_cents": int(s["est_cost_cents"]),
            }
            for s in plan.get("suggestions") or []
        ]
        payload_hash = sha256_hex(canonical_json({
            "action": "replenishment", "warehouse_id": request.warehouse_id, "suggestions": suggestions,
        }))
        proposal = {
            "action": "replenishment",
            "domain": "supply",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": [s["sku_id"] for s in suggestions]},
            "params": {
                "suggestions": suggestions,
                "total_cost_cents": int(plan.get("total_cost_cents") or 0),
                "budget_cents": int(plan.get("budget_cents") or 0) or 1,
                "budget_ok": bool(plan.get("budget_ok")),
                "policy_version": str(plan.get("policy_version") or ""),
            },
            "calc_id": str(plan["plan_calc_id"]),
            "policy_version": str(plan.get("policy_version") or ""),
            "snapshot_version": int(state["snapshot"]["version"]),
            "snapshot_hash": str(state["snapshot"]["hash"]),
            "expected_payload_hash": payload_hash,
            "evidence_refs": list(res.citations),
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": proposal["policy_version"] or "v1",
            "citation": c, "summary": "补货计划引用", "payload": {},
        } for c in res.citations]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "suggestion_count": len(suggestions),
                "total_cost_cents": proposal["params"]["total_cost_cents"],
            }, now,
        )
        return rec

    def _run_replenishment_plan(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        """A03 read-only planning brief: strict v5 suggestions + procurement risk overlay."""
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started", {"role": "replenishment"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args: dict[str, Any] = {"warehouse_id": request.warehouse_id}
        if request.sku_ids:
            args["sku_ids"] = list(request.sku_ids)
        workbench_res = tools.invoke(ctx, "replenishment_workbench", args)
        procurement_res = tools.invoke(ctx, "procurement_overview", {"warehouse_id": request.warehouse_id})
        workbench = workbench_res.result
        procurement = procurement_res.result
        if (
            int(workbench.get("snapshot_version") or 0) != int(procurement.get("snapshot_version") or 0)
            or str(workbench.get("snapshot_hash") or "") != str(procurement.get("snapshot_hash") or "")
        ):
            raise AppError(
                ErrorCode.SNAPSHOT_MISMATCH,
                "replenishment_workbench 与 procurement_overview 快照版本/哈希不一致",
            )
        policy_version = str(workbench.get("policy_version") or "")
        suggestions = [{
            "sku_id": str(s["sku_id"]),
            "classification": str(s["classification"]),
            "suggested_qty": int(s["suggested_qty"]),
            "transport": str(s["transport"]),
            "est_cost_cents": int(s["est_cost_cents"]),
        } for s in (workbench.get("suggestions") or []) if int(s.get("suggested_qty") or 0) > 0]
        lines = list(workbench.get("lines") or [])
        blocked_skus = [{
            "sku_id": str(line["sku_id"]),
            "block_reasons": list(line.get("block_reasons") or []),
        } for line in sorted(lines, key=lambda x: str(x.get("sku_id"))) if line.get("supply_blocked")]
        blocked_sku_ids = [b["sku_id"] for b in blocked_skus]
        total_cost_cents = int(workbench.get("total_cost_cents") or 0)
        budget_cents = int(workbench.get("budget_cents") or 0) or 1
        budget_ok = bool(workbench.get("budget_ok"))

        relevant_suppliers = sorted({
            str(sid) for sid in (
                [s.get("supplier_id") for s in (workbench.get("suggestions") or [])]
                + [line.get("supplier_id") for line in lines if line.get("supply_blocked")]
            ) if sid
        })
        scorecards = {str(c.get("supplier_id")): c for c in (procurement.get("suppliers") or [])}
        supplier_risks: list[dict[str, Any]] = []
        risk_notes: list[str] = []
        for blocked in blocked_skus:
            risk_notes.append(
                f"{blocked['sku_id']} 被阻断（{', '.join(blocked['block_reasons'])}），不输出补货建议。"
            )
        for sid in relevant_suppliers:
            card = scorecards.get(sid)
            if card is None:
                entry = {
                    "supplier_id": sid,
                    "supplier_name": sid,
                    "status": "NO_DATA",
                    "score": None,
                    "on_time_rate_bps": None,
                    "sample_size": 0,
                    "min_sample": int(procurement.get("scorecard_min_sample") or 1),
                    "overdue_po_count": 0,
                    "qc_exception_po_count": 0,
                    "qty_discrepancy_po_count": 0,
                    "risk_notes": ["采购履约未返回该供应商评分卡，不推断履约表现。"],
                }
            else:
                status = str(card.get("status") or "")
                sample_size = int(card.get("sample_size") or 0)
                min_sample = int(card.get("min_sample") or 0) or 1
                scored = status == "SCORED" and sample_size >= min_sample
                score = card.get("score") if scored else None
                rate = card.get("on_time_rate_bps") if scored else None
                notes: list[str] = []
                if scored:
                    notes.append(
                        f"近 {int(card.get('window_days') or procurement.get('scorecard_window_days') or 0)} 天"
                        f"准时率 {float(score):.2f}%（样本 {sample_size} 张）。"
                    )
                else:
                    notes.append(
                        f"{card.get('message') or '样本不足，暂不评分'}；已完成采购单 {sample_size} 张，"
                        f"至少需要 {min_sample} 张，不评分。"
                    )
                if int(card.get("overdue_po_count") or 0) > 0:
                    notes.append(f"未到齐逾期采购单 {int(card['overdue_po_count'])} 张。")
                if int(card.get("qc_exception_po_count") or 0) > 0:
                    notes.append(f"质检异常采购单 {int(card['qc_exception_po_count'])} 张。")
                if int(card.get("qty_discrepancy_po_count") or 0) > 0:
                    notes.append(f"数量差异采购单 {int(card['qty_discrepancy_po_count'])} 张。")
                entry = {
                    "supplier_id": sid,
                    "supplier_name": str(card.get("supplier_name") or sid),
                    "status": status,
                    "score": score,
                    "on_time_rate_bps": rate,
                    "sample_size": sample_size,
                    "min_sample": min_sample,
                    "overdue_po_count": int(card.get("overdue_po_count") or 0),
                    "qc_exception_po_count": int(card.get("qc_exception_po_count") or 0),
                    "qty_discrepancy_po_count": int(card.get("qty_discrepancy_po_count") or 0),
                    "risk_notes": notes,
                }
                risk_notes.append(f"供应商 {sid}：{' '.join(notes)}")
            supplier_risks.append(entry)

        recommended_actions: list[str] = []
        if blocked_skus:
            recommended_actions.append(
                "先核对阻断 SKU 的收货与质检差异，解除阻断后再纳入补货审批："
                + ",".join(blocked_sku_ids)
                + "。"
            )
        if not budget_ok:
            recommended_actions.append("基准计划超出预算，禁止直接提交执行，由人工调整需求或预算后重新计算。")
        problematic = [
            r["supplier_id"] for r in supplier_risks
            if r["overdue_po_count"] or r["qc_exception_po_count"] or r["qty_discrepancy_po_count"]
        ]
        if problematic:
            recommended_actions.append(
                "与供应商核实未关闭采购单异常（逾期/质检/数量差异）后再提交人工审批："
                + ",".join(problematic)
                + "。"
            )
        if suggestions:
            recommended_actions.append(
                f"按 {policy_version} 基准建议提交人工审批（{len(suggestions)} 个 SKU，合计 "
                f"{total_cost_cents} 分）；Agent 不改写数量。"
            )
        else:
            recommended_actions.append("当前没有正建议，无需提交补货审批。")

        base_summary = (
            f"{request.warehouse_id} 基于 {policy_version}：{len(lines)} 个 SKU，"
            f"{len(suggestions)} 个正建议，预计成本 {total_cost_cents} 分，"
            f"预算上限 {budget_cents} 分（{'预算内' if budget_ok else '超预算'}）；"
            f"阻断 SKU {len(blocked_sku_ids)} 个，供应商风险 {len(supplier_risks)} 项。"
        )
        planning = {
            "policy_version": policy_version,
            "base_summary": base_summary,
            "blocked_sku_ids": blocked_sku_ids,
            "blocked_skus": blocked_skus,
            "supplier_risks": supplier_risks,
            "risk_notes": risk_notes,
            "recommended_actions": recommended_actions,
            "scope_basis": "V5_WORKBENCH_POSITIVE_SUGGESTIONS",
        }
        params = {
            "suggestions": suggestions,
            "total_cost_cents": total_cost_cents,
            "budget_cents": budget_cents,
            "budget_ok": budget_ok,
            "policy_version": policy_version,
            "planning": planning,
        }
        payload_hash = sha256_hex(canonical_json({
            "action": "replenishment", "warehouse_id": request.warehouse_id, "params": params,
        }))
        evidence_refs = list(dict.fromkeys(
            [str(c) for c in workbench_res.citations] + [str(c) for c in procurement_res.citations]
        ))
        proposal = {
            "action": "replenishment",
            "domain": "supply",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": [s["sku_id"] for s in suggestions]},
            "params": params,
            "calc_id": str(workbench.get("plan_calc_id") or ""),
            "policy_version": policy_version,
            "snapshot_version": int(state["snapshot"]["version"]),
            "snapshot_hash": str(state["snapshot"]["hash"]),
            "expected_payload_hash": payload_hash,
            "evidence_refs": evidence_refs,
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": policy_version or "v5",
            "citation": c, "summary": "补货规划只读引用", "payload": {},
        } for c in evidence_refs]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "suggestion_count": len(suggestions),
                "blocked_sku_count": len(blocked_sku_ids),
                "total_cost_cents": total_cost_cents,
            }, now,
        )
        return rec

    def _run_competitor_diff(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        """A03 read-only competitor diff brief: operations overview + demo competitor snapshot."""
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started",
            {"role": "replenishment", "scene": "COMPETITOR_DIFF"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args = {"warehouse_id": request.warehouse_id, "window_days": 30}
        overview_res = tools.invoke(ctx, "operations_overview", args)
        diff_res = tools.invoke(ctx, "competitor_diff", args)
        overview = overview_res.result
        diff = diff_res.result
        freshness = diff.get("data_freshness") or {}
        supply_version = int(overview.get("snapshot_version") or 0)
        supply_hash = str(overview.get("snapshot_hash") or "")
        diff_version = int(freshness.get("supply_snapshot_version") or 0)
        diff_hash = str(freshness.get("supply_snapshot_hash") or "")
        if supply_version <= 0 or supply_version != diff_version or not supply_hash or supply_hash != diff_hash:
            raise AppError(
                ErrorCode.SNAPSHOT_MISMATCH,
                "operations_overview 与 competitor_diff 供应快照版本/哈希不一致",
            )
        market_snapshot = dict(diff.get("snapshot") or {})
        market_snapshot_id = str(market_snapshot.get("snapshot_id") or "")
        if not market_snapshot_id:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "competitor_diff 缺少市场快照标识")
        policy_version = str(diff.get("policy_version") or "")
        rows: list[dict[str, Any]] = []
        for row in diff.get("rows") or []:
            price_cmp = row.get("price_comparison") or {}
            rows.append({
                "sku_id": str(row.get("sku_id") or ""),
                "positioning": str(row.get("positioning") or "UNKNOWN"),
                "price_gap_vs_lowest_bps": (
                    None if price_cmp.get("own_vs_lowest_bps") is None
                    else int(price_cmp["own_vs_lowest_bps"])
                ),
                "suggestion_codes": [str(s.get("code") or "") for s in (row.get("suggestions") or [])],
                "pending_match_count": int(row.get("pending_offer_count") or 0),
            })
        summary = dict(diff.get("summary") or {})
        disclaimer = (
            "演示合成市场快照与自有卖点档案（非真实抓取）；低置信度匹配需人工确认；"
            "只做竞品差异对比与调整建议，不自动改价、上架、下架、补货、审批或执行。"
        )
        competitor_block = {
            "snapshot_id": f"SUPPLY-v{supply_version}",
            "market_snapshot_id": market_snapshot_id,
            "market_as_of": str(market_snapshot.get("as_of") or ""),
            "window_days": int(diff.get("window_days") or 30),
            "policy_version": policy_version,
            "match_confidence_threshold": float(diff.get("match_confidence_threshold") or 0.75),
            "high_priority_suggestion_count": int(summary.get("high_priority_suggestion_count") or 0),
            "rows": rows,
            "pending_match_count": int(summary.get("pending_match_offer_count") or 0),
            "unmatched_offer_count": int(summary.get("unmatched_offer_count") or 0),
            "disclaimer": disclaimer,
        }
        params = {"competitor": competitor_block}
        payload_hash = sha256_hex(canonical_json({
            "action": "competitor_diff", "warehouse_id": request.warehouse_id, "params": params,
        }))
        evidence_refs = list(dict.fromkeys(
            [str(c) for c in overview_res.citations] + [str(c) for c in diff_res.citations]
        ))
        proposal = {
            "action": "competitor_diff",
            "domain": "competitor_diff",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": sorted(r["sku_id"] for r in rows)},
            "params": params,
            "calc_id": f"CALC-M23-{payload_hash[:12]}",
            "policy_version": policy_version,
            "snapshot_version": supply_version,
            "snapshot_hash": supply_hash,
            "expected_payload_hash": payload_hash,
            "evidence_refs": evidence_refs,
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": policy_version or "v1",
            "citation": c, "summary": "竞品差异只读引用", "payload": {},
        } for c in evidence_refs]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "row_count": len(rows), "market_snapshot_id": market_snapshot_id,
                "pending_match_count": competitor_block["pending_match_count"],
                "policy_version": policy_version,
            }, now,
        )
        return rec

    def _run_product_selection(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        """A03 read-only selection brief: operations overview + demo market snapshot candidates."""
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started",
            {"role": "replenishment", "scene": "PRODUCT_SELECTION"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args = {"warehouse_id": request.warehouse_id, "window_days": 30}
        overview_res = tools.invoke(ctx, "operations_overview", args)
        selection_res = tools.invoke(ctx, "selection_candidates", args)
        overview = overview_res.result
        selection = selection_res.result
        freshness = selection.get("data_freshness") or {}
        supply_version = int(overview.get("snapshot_version") or 0)
        supply_hash = str(overview.get("snapshot_hash") or "")
        sel_version = int(freshness.get("supply_snapshot_version") or 0)
        sel_hash = str(freshness.get("supply_snapshot_hash") or "")
        if supply_version <= 0 or supply_version != sel_version or not supply_hash or supply_hash != sel_hash:
            raise AppError(
                ErrorCode.SNAPSHOT_MISMATCH,
                "operations_overview 与 selection_candidates 供应快照版本/哈希不一致",
            )
        market_snapshot = dict(selection.get("snapshot") or {})
        market_snapshot_id = str(market_snapshot.get("snapshot_id") or "")
        if not market_snapshot_id:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "selection_candidates 缺少市场快照标识")
        policy_version = str(selection.get("policy_version") or "")
        weights = {str(k): int(v) for k, v in (selection.get("weights") or {}).items()}
        candidates: list[dict[str, Any]] = []
        for c in selection.get("candidates") or []:
            breakdown = {
                str(k): (None if v is None else int(v))
                for k, v in (c.get("score_breakdown") or {}).items()
            }
            candidates.append({
                "offer_id": str(c.get("offer_id") or ""),
                "matched_sku_id": None if c.get("matched_sku_id") is None else str(c.get("matched_sku_id")),
                "recommendation": str(c.get("recommendation") or ""),
                "score_total": None if c.get("score_total") is None else int(c.get("score_total")),
                "score_breakdown": breakdown,
                "missing_dimensions": [str(d) for d in (c.get("missing_dimensions") or [])],
            })
        matched_sku_ids = sorted({
            c["matched_sku_id"] for c in candidates if c["matched_sku_id"]
        })
        disclaimer = (
            "演示合成市场快照（非真实抓取）；评分为确定性规则辅助排序，毛利为商品成本估算；"
            "只做选品建议，不自动改价、上架、下架、补货、审批或执行。"
        )
        selection_block = {
            "snapshot_id": f"SUPPLY-v{supply_version}",
            "market_snapshot_id": market_snapshot_id,
            "market_as_of": str(market_snapshot.get("as_of") or ""),
            "window_days": int(selection.get("window_days") or 30),
            "weights": weights,
            "candidates": candidates,
            "disclaimer": disclaimer,
        }
        params = {"selection": selection_block}
        payload_hash = sha256_hex(canonical_json({
            "action": "product_selection", "warehouse_id": request.warehouse_id, "params": params,
        }))
        evidence_refs = list(dict.fromkeys(
            [str(c) for c in overview_res.citations] + [str(c) for c in selection_res.citations]
        ))
        proposal = {
            "action": "product_selection",
            "domain": "product_selection",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": matched_sku_ids},
            "params": params,
            "calc_id": f"CALC-M22-{payload_hash[:12]}",
            "policy_version": policy_version,
            "snapshot_version": supply_version,
            "snapshot_hash": supply_hash,
            "expected_payload_hash": payload_hash,
            "evidence_refs": evidence_refs,
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": policy_version or "v1",
            "citation": c, "summary": "选品评估只读引用", "payload": {},
        } for c in evidence_refs]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "candidate_count": len(candidates),
                "market_snapshot_id": market_snapshot_id,
                "policy_version": policy_version,
            }, now,
        )
        return rec

    def _run_domain(self, state: dict[str, Any], node_id: str, domain: str) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        role_code = _DOMAIN_ROLE_CODE[domain]
        role_name = DB_ROLE_BY_CODE[role_code]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(state, "coordinator", role_name, "task_started", {"role": role_name}, now)
        analyzer = DOMAIN_ANALYZERS[domain]
        res = analyzer(
            request.warehouse_id, request.as_of,
            snapshot_id=str(snapshot["snapshot_id"]),
        )
        validate_artifact("PROPOSAL_BRIEF", {
            "action": domain, "domain": domain,
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": list(request.sku_ids)},
            "params": {"status": res["status"], "metrics": res["metrics"], "facts": res["facts"]},
            "calc_id": "CALC-" + role_code + "-" + analysis_id[-8:],
            "policy_version": f"M6-{domain.upper()}-v1",
            "snapshot_version": int(snapshot["version"]), "snapshot_hash": str(snapshot["hash"]),
            "expected_payload_hash": "0" * 64,
            "evidence_refs": list(res["citations"]),
        })
        payload_hash = sha256_hex(canonical_json({
            "action": domain, "domain": domain, "warehouse_id": request.warehouse_id,
            "params": {"status": res["status"], "metrics": res["metrics"], "facts": res["facts"]},
        }))
        proposal = {
            "action": domain, "domain": domain,
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": list(request.sku_ids)},
            "params": {"status": res["status"], "metrics": res["metrics"], "facts": res["facts"]},
            "calc_id": "CALC-" + role_code + "-" + analysis_id[-8:],
            "policy_version": f"M6-{domain.upper()}-v1",
            "snapshot_version": int(snapshot["version"]),
            "snapshot_hash": str(snapshot["hash"]),
            "expected_payload_hash": payload_hash,
            "evidence_refs": list(res["citations"]),
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", role_name, proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": "v1",
            "citation": c, "summary": f"{role_name} 领域规则引用", "payload": {},
        } for c in res["citations"]]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, role_name, "synthesis", "proposal_ready",
            {"artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
             "domain": domain, "status": res["status"]}, now,
        )
        return rec

    def _run_joint_proposal(
        self, state: dict[str, Any], replenishment_rec: dict[str, Any], domain_recs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        metrics: list[dict[str, Any]] = []
        facts: list[str] = []
        citations: list[str] = []
        status = "OK"
        for rec in domain_recs:
            params = rec["payload"].get("params") or {}
            metrics.extend(params.get("metrics") or [])
            facts.extend(params.get("facts") or [])
            if params.get("status") != "OK":
                status = "BLOCKED"
            for c in rec["payload"].get("evidence_refs") or []:
                if c not in citations:
                    citations.append(c)
        replenishment = replenishment_rec.get("payload") or {}
        if replenishment.get("action") == "replenishment":
            suggestions = (replenishment.get("params") or {}).get("suggestions") or []
            for c in replenishment.get("evidence_refs") or []:
                if c not in citations:
                    citations.append(c)
            facts.insert(0, f"补货建议 {len(suggestions)} 个 SKU，预计成本 "
                            f"{(replenishment.get('params') or {}).get('total_cost_cents', 0)} 分。")
        else:
            status = "BLOCKED"
        if not citations:
            for item in state["artifacts"]:
                if item["kind"] == "EVIDENCE_BUNDLE":
                    for it in (item.get("payload") or {}).get("items") or []:
                        if it.get("citation") and it["citation"] not in citations:
                            citations.append(it["citation"])
        params = {"status": status, "metrics": metrics, "facts": facts}
        proposal = {
            "action": "joint", "domain": "joint",
            "target": {"warehouse_id": request.warehouse_id,
                       "sku_ids": list((replenishment.get("target") or {}).get("sku_ids") or request.sku_ids)},
            "params": params,
            "calc_id": "CALC-JOINT-" + analysis_id[-8:],
            "policy_version": "M6-JOINT-v1",
            "snapshot_version": int(snapshot["version"]),
            "snapshot_hash": str(snapshot["hash"]),
            "expected_payload_hash": sha256_hex(canonical_json({
                "action": "joint", "warehouse_id": request.warehouse_id, "params": params,
            })),
            "evidence_refs": citations,
        }
        return self._persist_artifact(state, "PROPOSAL_BRIEF", "synthesis", proposal, now)

    def _run_domain_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], domain_recs: list[dict[str, Any]], *,
        revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        params = proposal.get("params") or {}
        citations: list[str] = []
        for item in bundle["items"]:
            if item["citation"] not in citations:
                citations.append(item["citation"])
        for c in proposal.get("evidence_refs") or []:
            if c not in citations:
                citations.append(c)
        metrics = list(params.get("metrics") or [])
        facts = list(params.get("facts") or [])
        for m in metrics:
            if m.get("citation") and m["citation"] not in citations:
                citations.append(m["citation"])
        if not citations:
            citations.append(f"snapshot:{snapshot['snapshot_id']}:supply")
        metric_map = {m["metric_key"]: m["value"] for m in metrics}
        scene = request.scene
        if scene == "FULFILLMENT":
            base_summary = (
                f"{request.warehouse_id} 履约风险订单 {metric_map.get('fulfillment_risk_orders', '0')} 单"
                f"（评估 {metric_map.get('fulfillment_evaluated_orders', '0')} 单）。"
            )
            title = f"{request.warehouse_id} 履约风险分析报告"
            domain_label = "履约"
        elif scene == "VOC":
            if params.get("status") == "OK":
                base_summary = (
                    f"{request.warehouse_id} VOC 投诉率 {metric_map.get('voc_complaint_rate', '0')}%"
                    f"（{metric_map.get('voc_complaint_orders', '0')}/{metric_map.get('voc_signed_orders', '0')} 签收订单）。"
                )
            else:
                base_summary = f"{request.warehouse_id} VOC 指标阻断，不输出不可信投诉率。"
            title = f"{request.warehouse_id} VOC 分析报告"
            domain_label = "VOC"
        elif scene == "CONTRIBUTION":
            base_summary = (
                f"{request.warehouse_id} 经营贡献 {metric_map.get('contribution_margin', '0')} USD，"
                f"退款后贡献 {metric_map.get('contribution_after_refund', '0')} USD。"
            )
            title = f"{request.warehouse_id} 经营贡献分析报告"
            domain_label = "经营贡献"
        else:
            replenishment_fact = next((f for f in facts if f.startswith("补货建议")), "补货建议 0 个 SKU")
            base_summary = (
                f"{request.warehouse_id} 联合分析完成：{replenishment_fact}"
                f"履约风险订单 {metric_map.get('fulfillment_risk_orders', '0')} 单，"
                f"VOC 投诉率 {metric_map.get('voc_complaint_rate', '0')}%，"
                f"经营贡献 {metric_map.get('contribution_margin', '0')} USD。"
            )
            title = f"{request.warehouse_id} 联合经营分析报告"
            domain_label = "联合"
        facts = facts + [f"证据包共 {len(bundle['items'])} 条可核验证据（快照/知识/SQL）。"]
        hypotheses = [
            "若输入快照与业务窗口保持不变，本报告结论在策略版本有效期内成立。",
            "领域指标变化需结合后续观察窗口验证，不代表因果。",
        ]
        limitations = [
            "仅基于固定快照与确定性规则基线，不含图投影与外部实时数据。",
            "本报告仅为分析建议，未冻结提案、未经过审批门禁、未执行任何写操作。",
        ]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": scene, "citations": citations[:20],
        }
        gateway = self._gateway()
        try:
            response = gateway.call_with_degradation(
                "a07_synthesis", build_model_messages("a07_synthesis", model_context),
                response_schema=SUMMARY_RESPONSE_SCHEMA, budget=state["budget"],
            )
            if response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = response.degraded_reason
            state["tokens"] += int(response.total_tokens)
            summary = response.structured["summary"].strip() if response.structured else base_summary
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            summary = base_summary
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": [],
            "metrics": metrics,
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": proposal["policy_version"],
                "as_of": request.as_of,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(state, report_payload, snapshot["snapshot_id"], now)
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": 0,
                "citations_count": len(citations), "scene": scene,
            }, now,
        )
        return rec

    def _run_replenishment_plan_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], *, revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        params = proposal.get("params") or {}
        planning = params.get("planning") or {}
        suggestions = list(params.get("suggestions") or [])
        plan_citations = [str(c) for c in (proposal.get("evidence_refs") or [])]
        fallback_citation = (
            next((c for c in plan_citations if c.startswith("snapshot:")), "")
            or next(iter(plan_citations), "")
        )
        if not fallback_citation:
            fallback_citation = next(
                (str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")),
                f"snapshot:{snapshot['snapshot_id']}:supply",
            )
        findings = [{
            "sku_id": s["sku_id"],
            "classification": s["classification"],
            "suggested_qty": int(s["suggested_qty"]),
            "transport": s["transport"],
            "est_cost_cents": int(s["est_cost_cents"]),
            "citation": fallback_citation,
        } for s in suggestions]
        citations: list[str] = []
        for citation in (
            [f["citation"] for f in findings]
            + [str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")]
            + plan_citations
        ):
            if citation and citation not in citations:
                citations.append(citation)
        policy_version = str(planning.get("policy_version") or proposal.get("policy_version") or "")
        blocked_skus = list(planning.get("blocked_skus") or [])
        supplier_risks = list(planning.get("supplier_risks") or [])
        total_cost_cents = int(params.get("total_cost_cents") or 0)
        budget_cents = int(params.get("budget_cents") or 0)
        budget_ok = bool(params.get("budget_ok"))
        facts: list[str] = [
            f"基准口径：{planning.get('base_summary') or ''}".strip(),
        ]
        for finding in findings:
            facts.append(
                f"{finding['sku_id']} 分类 {finding['classification']}，建议补货 "
                f"{finding['suggested_qty']} 件，运输 {finding['transport']}，预计成本 "
                f"{finding['est_cost_cents']} 分。"
            )
        for blocked in blocked_skus:
            facts.append(
                f"{blocked['sku_id']} 被阻断（{', '.join(blocked.get('block_reasons') or [])}），"
                "不输出补货建议，需先核对收货/质检数据。"
            )
        for risk in supplier_risks:
            sid = risk.get("supplier_id")
            name = risk.get("supplier_name") or sid
            counts = (
                f"逾期 {risk.get('overdue_po_count', 0)} 张、质检异常 "
                f"{risk.get('qc_exception_po_count', 0)} 张、数量差异 "
                f"{risk.get('qty_discrepancy_po_count', 0)} 张"
            )
            if risk.get("status") == "SCORED" and risk.get("score") is not None:
                facts.append(
                    f"供应商 {sid}（{name}）准时率 {float(risk['score']):.2f}%"
                    f"（样本 {risk.get('sample_size', 0)}/{risk.get('min_sample', 0)} 张）；{counts}。"
                )
            else:
                facts.append(
                    f"供应商 {sid}（{name}）状态 {risk.get('status')}，样本 "
                    f"{risk.get('sample_size', 0)}/{risk.get('min_sample', 0)} 张，样本不足或未评分，"
                    f"不输出分数；{counts}。"
                )
        facts.append(
            f"预算结论：合计 {total_cost_cents} 分，预算上限 {budget_cents} 分，"
            + ("预算内。" if budget_ok else "超出预算，禁止直接提交执行。")
        )
        facts.append(f"证据包共 {len(bundle.get('items') or [])} 条可核验证据（快照/知识/SQL）。")
        if suggestions:
            base_summary = (
                f"{request.warehouse_id} 基于 {policy_version}：{len(suggestions)} 个 SKU 正建议，"
                f"预计成本 {total_cost_cents} 分，预算上限 {budget_cents} 分，"
                + ("预算内。" if budget_ok else "超出预算，禁止直接提交执行。")
                + f"阻断 SKU {len(blocked_skus)} 个。"
            )
        else:
            base_summary = (
                f"{request.warehouse_id} 基于 {policy_version}：当前没有正建议，无需提交补货审批；"
                f"阻断 SKU {len(blocked_skus)} 个。"
            )
        if any(risk.get("status") != "SCORED" for risk in supplier_risks):
            base_summary += "部分供应商样本不足或未评分，不输出评分。"
        title = f"{request.warehouse_id} 补货规划报告（v5 规则基准 + 履约风险）"
        hypotheses = [
            "若快照、v5 策略与采购履约事实保持不变，本规划解读在当前策略有效期内成立。",
            "供应商评分与履约异常变化需结合后续观察窗口复核，不代表因果关系。",
        ]
        limitations = [
            "Agent 只做证据整合、风险提示与审批前解读，不改写 v5 数量，不冻结/审批/执行。",
            "仅基于 SP-2027-04-v5 补货工作台与采购履约只读事实，不含外部实时数据；"
            "实际审批与执行仍须走人工门禁。",
        ]
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": request.scene, "suggestion_count": len(suggestions),
            "blocked_sku_count": len(blocked_skus), "citations": citations[:20],
        }
        gateway = self._gateway()
        try:
            response = gateway.call_with_degradation(
                "a07_synthesis", build_model_messages("a07_synthesis", model_context),
                response_schema=SUMMARY_RESPONSE_SCHEMA, budget=state["budget"],
            )
            if response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = response.degraded_reason
            state["tokens"] += int(response.total_tokens)
            summary = response.structured["summary"].strip() if response.structured else base_summary
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            summary = base_summary
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": findings,
            "metrics": [],
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": policy_version,
                "as_of": request.as_of,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(state, report_payload, snapshot["snapshot_id"], now)
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": len(findings),
                "citations_count": len(citations), "scene": request.scene,
            }, now,
        )
        return rec

    def _run_product_selection_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], *, revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        selection = (proposal.get("params") or {}).get("selection") or {}
        candidates = list(selection.get("candidates") or [])
        market_snapshot_id = str(selection.get("market_snapshot_id") or "")
        market_as_of = str(selection.get("market_as_of") or "")
        window_days = int(selection.get("window_days") or 30)
        policy_version = str(proposal.get("policy_version") or "")
        weights = dict(selection.get("weights") or {})
        plan_citations = [str(c) for c in (proposal.get("evidence_refs") or [])]
        fallback_citation = (
            next((c for c in plan_citations if c.startswith("market_snapshot:")), "")
            or next(iter(plan_citations), "")
            or next(
                (str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")),
                f"snapshot:{snapshot['snapshot_id']}:supply",
            )
        )
        findings: list[dict[str, Any]] = []
        for c in candidates:
            specific = f"market:{market_snapshot_id}:{c['offer_id']}"
            citation = specific if specific in plan_citations else fallback_citation
            findings.append({
                "offer_id": c["offer_id"],
                "matched_sku_id": c["matched_sku_id"],
                "recommendation": c["recommendation"],
                "score_total": c["score_total"],
                "citation": citation,
            })
        citations: list[str] = []
        for citation in (
            [f["citation"] for f in findings]
            + [str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")]
            + plan_citations
        ):
            if citation and citation not in citations:
                citations.append(citation)
        counts = {r: 0 for r in ("PRIORITIZE", "TEST", "WATCH", "AVOID", "INCOMPLETE")}
        for c in candidates:
            rec_key = str(c.get("recommendation") or "")
            counts[rec_key] = counts.get(rec_key, 0) + 1
        low_data_count = sum(
            1 for c in candidates
            if c.get("score_total") is None or bool(c.get("missing_dimensions"))
        )
        counts_text = "、".join(f"{k} {v}" for k, v in counts.items() if v > 0) or "无"
        facts: list[str] = [
            f"演示市场快照 {market_snapshot_id}（截至 {market_as_of}，合成演示非真实抓取）。",
            f"统计窗口 {window_days} 天，策略 {policy_version}，权重 {weights}；"
            f"候选 {len(candidates)} 个，档位分布：{counts_text}；低数据候选 {low_data_count} 个。",
        ]
        for c in candidates:
            score_text = "—" if c.get("score_total") is None else str(c["score_total"])
            missing = ",".join(c.get("missing_dimensions") or []) or "无"
            facts.append(
                f"候选 {c['offer_id']}：匹配 {c.get('matched_sku_id') or '未匹配'}，"
                f"档位 {c['recommendation']}，总分 {score_text}，缺失维度 {missing}。"
            )
        facts.append(f"证据包共 {len(bundle.get('items') or [])} 条可核验证据（快照/知识/SQL/演示市场）。")
        if candidates:
            base_summary = (
                f"{request.warehouse_id} 选品评估（演示市场快照 {market_snapshot_id}）："
                f"候选 {len(candidates)} 个（{counts_text}），低数据候选 {low_data_count} 个；"
                "仅提供选品辅助排序，不自动改价/上架/补货/审批/执行。"
            )
        else:
            base_summary = (
                f"{request.warehouse_id} 选品评估（演示市场快照 {market_snapshot_id}）："
                "当前演示市场快照无候选，不生成评分；不自动改价/上架/补货/审批/执行。"
            )
        hypotheses = [
            "若演示市场快照与销售窗口数据保持不变，本次辅助排序在当前策略版本下成立；"
            "不代表真实销量、利润保证或竞品实际经营数据。",
        ]
        limitations = [
            "演示合成市场快照，非真实抓取，不能用于真实市场研判或对外承诺。",
            "毛利为商品成本估算（未含平台费/广告/物流），不等同贡献毛利；毛利缺失或维度缺失时按规则置 INCOMPLETE 或按可用权重归一化，不填补分数。",
            "只做选品辅助排序与建议，不自动改价、上架、下架、补货、审批或执行。",
        ]
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        title = f"{request.warehouse_id} 选品评估报告（演示市场快照）"
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": request.scene, "market_snapshot_id": market_snapshot_id,
            "candidate_count": len(candidates), "citations": citations[:20],
        }
        gateway = self._gateway()
        try:
            response = gateway.call_with_degradation(
                "a07_synthesis", build_model_messages("a07_synthesis", model_context),
                response_schema=SUMMARY_RESPONSE_SCHEMA, budget=state["budget"],
            )
            if response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = response.degraded_reason
            state["tokens"] += int(response.total_tokens)
            summary = response.structured["summary"].strip() if response.structured else base_summary
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            summary = base_summary
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": findings,
            "metrics": [],
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": policy_version,
                "as_of": request.as_of,
                "market_snapshot_id": market_snapshot_id,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(state, report_payload, snapshot["snapshot_id"], now)
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": len(findings),
                "citations_count": len(citations), "scene": request.scene,
            }, now,
        )
        return rec

    def _run_competitor_diff_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], *, revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        competitor = (proposal.get("params") or {}).get("competitor") or {}
        rows = list(competitor.get("rows") or [])
        market_snapshot_id = str(competitor.get("market_snapshot_id") or "")
        market_as_of = str(competitor.get("market_as_of") or "")
        window_days = int(competitor.get("window_days") or 30)
        policy_version = str(proposal.get("policy_version") or "")
        threshold = float(competitor.get("match_confidence_threshold") or 0.75)
        pending_match_count = int(competitor.get("pending_match_count") or 0)
        unmatched_offer_count = int(competitor.get("unmatched_offer_count") or 0)
        high_priority_suggestion_count = int(competitor.get("high_priority_suggestion_count") or 0)
        plan_citations = [str(c) for c in (proposal.get("evidence_refs") or [])]
        fallback_citation = (
            next((c for c in plan_citations if c.startswith("market_snapshot:")), "")
            or next(iter(plan_citations), "")
            or next(
                (str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")),
                f"snapshot:{snapshot['snapshot_id']}:supply",
            )
        )
        findings: list[dict[str, Any]] = []
        for row in rows:
            findings.append({
                "sku_id": row["sku_id"],
                "positioning": row["positioning"],
                "suggestion_codes": list(row.get("suggestion_codes") or []),
                "citation": fallback_citation,
            })
        citations: list[str] = []
        for citation in (
            [f["citation"] for f in findings]
            + [str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")]
            + plan_citations
        ):
            if citation and citation not in citations:
                citations.append(citation)
        suggestion_total = sum(len(r.get("suggestion_codes") or []) for r in rows)
        facts: list[str] = [
            f"演示市场快照 {market_snapshot_id}（截至 {market_as_of}，合成演示非真实抓取）；"
            f"自动匹配阈值 {threshold:.2f}。",
            f"统计窗口 {window_days} 天，策略 {policy_version}；对比 SKU {len(rows)} 个，"
            f"建议 {suggestion_total} 条（高优先级 {high_priority_suggestion_count} 条），"
            f"低置信度待人工确认 {pending_match_count} 条，未匹配 offer {unmatched_offer_count} 条。",
        ]
        for r in rows:
            codes = "、".join(r.get("suggestion_codes") or []) or "无"
            gap = r.get("price_gap_vs_lowest_bps")
            gap_text = "缺失" if gap is None else f"{gap} bps"
            facts.append((
                f"SKU {r['sku_id']}：价格定位 {r['positioning']}，相对竞品最低价 {gap_text}，"
                f"待确认匹配 {int(r.get('pending_match_count') or 0)} 条，建议 {codes}。"
            )[:400])
        facts.append(f"证据包共 {len(bundle.get('items') or [])} 条可核验证据（供应快照、演示市场快照）。")
        base_summary = (
            f"{request.warehouse_id} 竞品差异与调整建议（演示市场快照 {market_snapshot_id}）："
            f"对比 SKU {len(rows)} 个、建议 {suggestion_total} 条（高优先级 {high_priority_suggestion_count} 条）、"
            f"低置信度匹配待人工确认 {pending_match_count} 条、未匹配 offer {unmatched_offer_count} 条；"
            "仅提供只读建议，不自动改价/上架/补货/审批/执行。"
        )[:1200]
        hypotheses = [
            "若演示市场快照、自有卖点档案与销售窗口数据保持不变，本次差异判断在当前策略版本下成立；"
            "低置信度匹配经人工确认后可能改变对比结论，且不代表真实竞品内部数据或利润保证。",
        ]
        limitations = [
            "演示合成市场快照与自有卖点档案，非真实抓取，不能用于真实市场研判或对外承诺。",
            "低置信度匹配需人工确认后可能改变结论；所有建议均需人工确认后由业务决定是否调整。",
            "毛利为商品成本估算（未含平台费/广告/物流），不等同贡献毛利。",
            "只做竞品差异对比与调整建议，不自动改价、上架、下架、补货、审批或执行。",
        ]
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"[:1200]
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        title = f"{request.warehouse_id} 竞品差异与调整建议报告（演示市场快照）"
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": request.scene, "market_snapshot_id": market_snapshot_id,
            "row_count": len(rows), "pending_match_count": pending_match_count,
            "citations": citations[:20],
        }
        gateway = self._gateway()
        try:
            response = gateway.call_with_degradation(
                "a07_synthesis", build_model_messages("a07_synthesis", model_context),
                response_schema=SUMMARY_RESPONSE_SCHEMA, budget=state["budget"],
            )
            if response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = response.degraded_reason
            state["tokens"] += int(response.total_tokens)
            summary = response.structured["summary"].strip() if response.structured else base_summary
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            summary = base_summary
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": findings,
            "metrics": [],
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": policy_version,
                "as_of": request.as_of,
                "market_snapshot_id": market_snapshot_id,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(state, report_payload, snapshot["snapshot_id"], now)
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": len(findings),
                "citations_count": len(citations), "scene": request.scene,
            }, now,
        )
        return rec

    def _run_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], *, revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        suggestions = proposal["params"]["suggestions"]
        plan_citations = list(proposal.get("evidence_refs") or [])
        primary_plan_citation = next(iter(plan_citations), "")
        findings: list[dict[str, Any]] = []
        for s in suggestions:
            citation = f"sku:{s['sku_id']}:classification"
            if citation not in plan_citations and primary_plan_citation:
                citation = primary_plan_citation
            findings.append({
                "sku_id": s["sku_id"], "classification": s["classification"],
                "suggested_qty": int(s["suggested_qty"]), "transport": s["transport"],
                "est_cost_cents": int(s["est_cost_cents"]), "citation": citation,
            })
        citations: list[str] = []
        for f in findings:
            if f["citation"] and f["citation"] not in citations:
                citations.append(f["citation"])
        for item in bundle["items"]:
            if item["citation"] not in citations:
                citations.append(item["citation"])
        for c in plan_citations:
            if c not in citations:
                citations.append(c)
        metrics: list[dict[str, Any]] = []
        for item in bundle["items"]:
            if item["type"] == "SQL":
                for row in (item.get("payload") or {}).get("rows") or []:
                    metrics.append({
                        "metric_key": "inventory_available_total",
                        "value": str(row.get("value")),
                        "unit": str(row.get("unit") or "qty"),
                        "citation": item["citation"],
                    })
        facts = [
            f"{f['sku_id']} 分类 {f['classification']}，建议补货 {f['suggested_qty']} 件，"
            f"运输 {f['transport']}，预计成本 {f['est_cost_cents']} 分。"
            for f in findings
        ]
        facts.extend(f"{m['metric_key']}={m['value']} {m['unit']}。" for m in metrics)
        if not facts:
            facts.append(f"{request.warehouse_id} 快照读取成功，未发现需要补货的 SKU。")
        hypotheses = [
            f"若促销节奏与到货假设保持不变，建议数量在 {proposal['policy_version']} 窗口内有效。",
        ]
        limitations = [
            "仅基于截至 as_of 的固定快照与规则基线，不含图投影与外部实时数据。",
            "本报告仅为分析建议，未冻结提案、未经过审批门禁、未执行任何写操作。",
        ]
        base_summary = (
            f"{request.warehouse_id} 共 {len(suggestions)} 个 SKU 建议补货，"
            f"预计成本 {proposal['params']['total_cost_cents']} 分，"
            f"预算上限 {proposal['params']['budget_cents']} 分，"
            + ("预算内。" if proposal["params"]["budget_ok"] else "超出预算，禁止直接执行。")
        )
        if not suggestions:
            base_summary = f"{request.warehouse_id} 当前没有需要补货的 SKU。"
        title = f"{request.warehouse_id} 补货分析报告"
        fact_citations: list[str] = []
        knowledge_fact_citations: list[str] = []
        if request.scene == "KNOWLEDGE":
            knowledge_items = [it for it in bundle["items"] if it.get("type") == "KNOWLEDGE"]
            knowledge_fact_citations = [str(it["citation"]) for it in knowledge_items]
            knowledge_facts = [
                str(it.get("summary") or "").strip()
                for it in knowledge_items if str(it.get("summary") or "").strip()
            ]
            facts = knowledge_facts or ["知识库未检索到可用片段。"]
            metrics = []
            findings = []
            citations = knowledge_fact_citations or citations
            hypotheses = ["回答仅适用于当前已授权知识库中的有效版本，政策更新后需重新检索。"]
            limitations = [
                "仅基于已授权且有效的知识库片段，不包含外部实时数据或未授权文档。",
                "若知识库未命中或版本过期，系统会明确披露证据不足，不编造政策结论。",
            ]
            base_summary = (
                f"知识库命中 {len(knowledge_items)} 条有效片段：{knowledge_facts[0]}"
                if knowledge_facts else "知识库未检索到可用片段，无法给出有依据的回答。"
            )
            title = f"{request.warehouse_id} 知识问答报告"
        if request.scene == "GRAPH":
            graph_items = [it for it in bundle["items"] if it.get("type") == "GRAPH"]
            fact_citations = [it["citation"] for it in graph_items]
            fact_citations = [it["citation"] for it in graph_items]
            graph_facts = [
                f"图路径 {it['citation']}：{it.get('summary') or ''}（来源表："
                f"{', '.join(str(n.get('source', {}).get('table')) for n in ((it.get('payload') or {}).get('path') or {}).get('nodes', []))}）。"
                for it in graph_items
            ]
            facts = graph_facts or ["图查询未返回可用路径。"]
            hypotheses = ["若同一快照的派生图投影未变化，图路径与来源引用保持有效。"]
            limitations = [
                "仅基于同一 READY 快照的派生 Neo4j 图投影，图结果不是独立事实源。",
                "只读图查询，不执行任何写入、审批或外部平台操作。",
            ]
            base_summary = (
                f"{request.warehouse_id} 图关系查询返回 {len(graph_items)} 条来源路径，"
                f"路径均带快照与来源表引用。"
            )
            title = f"{request.warehouse_id} 图关系分析报告"
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "suggestion_count": len(suggestions),
            "total_cost_cents": proposal["params"]["total_cost_cents"],
            "citations": citations[:20],
        }
        gateway = self._gateway()
        try:
            response = gateway.call_with_degradation(
                "a07_synthesis", build_model_messages("a07_synthesis", model_context),
                response_schema=SUMMARY_RESPONSE_SCHEMA, budget=state["budget"],
            )
            if response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = response.degraded_reason
            state["tokens"] += int(response.total_tokens)
            summary = response.structured["summary"].strip() if response.structured else base_summary
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            summary = base_summary
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": findings,
            "metrics": metrics,
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": proposal["policy_version"],
                "as_of": request.as_of,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(
            state, report_payload, snapshot["snapshot_id"], now,
            graph_fact_citations=fact_citations if request.scene == "GRAPH" else None,
            knowledge_fact_citations=(
                knowledge_fact_citations if request.scene == "KNOWLEDGE" else None
            ),
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": len(findings),
                "citations_count": len(citations),
            }, now,
        )
        return rec

    def _run_review(
        self, state: dict[str, Any], node_id: str, report_rec: dict[str, Any],
        bundle_rec: dict[str, Any], proposal_rec: dict[str, Any], *,
        revision: int, can_revise: bool,
    ) -> tuple[dict[str, Any], str]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        report = report_rec["payload"]
        hard = evaluate_hard_checks(report, bundle_rec["payload"], proposal_rec["payload"])
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "hard_checks": hard,
            "report_artifact_id": report_rec["artifact_id"],
            "summary": report["summary"],
            "citations_count": len(report["citations"]),
            "findings_count": len(report["findings"]),
        }
        gateway = self._gateway()
        try:
            response = gateway.call_with_degradation(
                "a08_review", build_model_messages("a08_review", model_context),
                response_schema=REVIEW_RESPONSE_SCHEMA, budget=state["budget"],
            )
            if response.degraded:
                state["degraded"] = True
                state["degraded_reason"] = response.degraded_reason
            state["tokens"] += int(response.total_tokens)
            model_verdict = response.structured["verdict"] if response.structured else (
                "PASS" if hard["ok"] else "INSUFFICIENT"
            )
            model_issues = list(response.structured["issues"]) if response.structured else []
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            model_verdict = "PASS" if hard["ok"] else "INSUFFICIENT"
            model_issues = []
        verdict, issues = combine_review_verdict(
            hard, model_verdict, model_issues, can_revise=can_revise,
        )
        verdict_payload = {
            "verdict": verdict, "issues": issues, "hard_checks": hard,
            "reviewed_artifact_id": report_rec["artifact_id"],
        }
        rec = self._persist_artifact(state, "REVIEW_VERDICT", "review", verdict_payload, now)
        if verdict in {"PASS", "INSUFFICIENT"}:
            self._finish_node(node_id, result_digest=rec["digest"])
            self._log_message(
                state, "review", "coordinator", "review_result",
                {"verdict": verdict, "issues": issues, "artifact_id": rec["artifact_id"]}, now,
            )
        return rec, verdict


def TradeServiceProxy(database: str | None):
    """Lazy import avoids touching trade service when only supply analysis runs."""
    from services.trade.service import TradeService

    return TradeService(database=database)