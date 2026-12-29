# -*- coding: utf-8 -*-
"""M3 minimal deterministic multi-agent analysis engine (A01–A08 read-only DAG)."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from app.agents.artifacts import validate_artifact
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

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"
_DOMAIN_ROLE_CODE = {"fulfillment": "A04", "voc": "A05", "contribution": "A06"}


@dataclass(frozen=True)
class AnalysisRequest:
    tenant_id: str
    env_id: str
    user_id: str
    question: str
    warehouse_id: str
    sku_ids: tuple[str, ...] = ()
    scope_warehouses: tuple[str, ...] = ()
    as_of: str = DEFAULT_AS_OF
    scene: str | None = None
    knowledge_query: str | None = None
    mode: str | None = None
    analysis_id: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    budget: RunBudget | None = field(default=None, repr=False)


@dataclass
class AnalysisResult:
    analysis_id: str
    status: str
    mode: str
    effective_mode: str
    error_code: str | None
    snapshot_id: str | None
    snapshot_hash: str | None
    report_id: str | None
    plan_version: int
    verdict: str | None
    degraded: bool
    degraded_reason: str | None
    summary: str
    artifacts: list[dict[str, Any]]
    nodes: dict[str, str]
    messages: int
    usage: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "analysis_id": self.analysis_id,
            "status": self.status,
            "mode": self.mode,
            "effective_mode": self.effective_mode,
            "error_code": self.error_code,
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "report_id": self.report_id,
            "plan_version": self.plan_version,
            "verdict": self.verdict,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
            "summary": self.summary,
            "artifacts": self.artifacts,
            "nodes": self.nodes,
            "messages": self.messages,
            "usage": self.usage,
        }


def evaluate_hard_checks(
    report: dict[str, Any],
    bundle: dict[str, Any],
    proposal: dict[str, Any],
    known_citations: set[str] | None = None,
) -> dict[str, Any]:
    """Deterministic A08 hard checks; model PASS can never override a failure here."""
    issues: list[dict[str, str]] = []

    def add(code: str, message: str) -> None:
        if not any(i["code"] == code for i in issues):
            issues.append({"code": code, "message": message})

    citations = report.get("citations") or []
    if not citations:
        add("CITATION_MISSING", "报告必须包含至少一条可核验引用")
    known = set(known_citations or set())
    for item in bundle.get("items") or []:
        if item.get("citation"):
            known.add(item["citation"])
    for ref in proposal.get("evidence_refs") or []:
        known.add(ref)
    unknown = [c for c in citations if c not in known]
    if unknown:
        add("CITATION_UNGROUNDED", f"引用未出现在证据板/提案引用中: {unknown[:3]}")
    scope = report.get("scope") or {}
    for field_name in ("tenant_id", "env_id", "warehouse_id", "snapshot_id", "policy_version", "as_of"):
        if not scope.get(field_name):
            add("SCOPE_INCOMPLETE", f"报告范围缺少字段: {field_name}")
    if not report.get("limitations"):
        add("MISSING_LIMITATION", "报告必须包含限制说明")
    if not bundle.get("items"):
        add("EVIDENCE_MISSING", "证据包为空")
    if not any(item.get("type") in {"METRIC", "SQL"} for item in bundle.get("items") or []):
        add("EVIDENCE_MISSING", "证据包缺少指标/快照/SQL 证据")
    quality = bundle.get("quality") or {}
    if quality.get("snapshot_id") != scope.get("snapshot_id"):
        add("SNAPSHOT_MISMATCH", "证据包与报告引用的快照不一致")
    if quality.get("snapshot_hash") != proposal.get("snapshot_hash"):
        add("SNAPSHOT_MISMATCH", "提案与证据包引用的快照哈希不一致")

    action = proposal.get("action")
    if action == "replenishment":
        suggestions = (proposal.get("params") or {}).get("suggestions") or []
        expected_findings = sorted(
            (
                str(s.get("sku_id")), str(s.get("classification")), int(s.get("suggested_qty")),
                str(s.get("transport")), int(s.get("est_cost_cents")),
            )
            for s in suggestions
        )
        actual_findings = sorted(
            (
                str(f.get("sku_id")), str(f.get("classification")), int(f.get("suggested_qty")),
                str(f.get("transport")), int(f.get("est_cost_cents")),
            )
            for f in report.get("findings") or []
        )
        if expected_findings != actual_findings:
            add("FINDINGS_MISMATCH", "报告建议行与 ProposalBrief 不一致")
        for finding in report.get("findings") or []:
            if finding.get("citation") not in known:
                add("FINDING_CITATION_UNKNOWN", f"建议行引用未在证据板中: {finding.get('sku_id')}")
        if not str(proposal.get("calc_id") or "").startswith("CALC-"):
            add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
    elif action in {"fulfillment", "voc", "contribution", "joint"}:
        if proposal.get("domain") != action and not (action == "joint" and proposal.get("domain") == "joint"):
            add("PROPOSAL_INVALID", "ProposalBrief 领域与动作不一致")
        if not str(proposal.get("calc_id") or "").startswith("CALC-"):
            add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
        params = proposal.get("params") or {}
        if params.get("status") not in {"OK", "BLOCKED"} or not isinstance(params.get("facts"), list):
            add("PROPOSAL_INVALID", "ProposalBrief 缺少领域参数")
        if report.get("findings"):
            add("FINDINGS_MISMATCH", "领域分析报告不得携带补货建议行")
    else:
        add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
    if any(k in proposal for k in ("staged", "change_id", "applied")):
        add("WRITE_IN_PROPOSAL", "ProposalBrief 不得包含已冻结/已执行写字段")
    return {"ok": not issues, "issues": issues}


def combine_review_verdict(
    hard: dict[str, Any], model_verdict: str, model_issues: list[dict[str, Any]],
    *, can_revise: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    """Combine deterministic hard checks with the model verdict (hard failure always wins)."""
    if not hard.get("ok"):
        verdict = "INSUFFICIENT"
        issues = list(hard.get("issues") or [])
        seen = {i.get("code") for i in issues}
        for issue in model_issues:
            if issue.get("code") not in seen:
                issues.append(issue)
                seen.add(issue.get("code"))
    else:
        verdict = model_verdict
        issues = list(model_issues)
    if verdict == "REVISE" and not can_revise:
        verdict = "INSUFFICIENT"
        issues = list(issues) + [{
            "code": "REVISE_LIMIT_REACHED",
            "message": "A08 最多只能 REVISE 一次，第二次复审仍未通过",
        }]
    return verdict, issues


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
                       graph_fact_citations: list[str] | None = None) -> str:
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
                    insert_claim(
                        "FACT",
                        f"{finding['sku_id']} 分类 {finding['classification']}，建议补货 {finding['suggested_qty']} 件，"
                        f"运输 {finding['transport']}，预计成本 {finding['est_cost_cents']} 分。",
                        [ev] if ev else all_ev,
                    )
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
                "snapshot_hash": snapshot["hash"],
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