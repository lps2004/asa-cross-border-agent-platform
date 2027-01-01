# -*- coding: utf-8 -*-
"""持久化与只读工具上下文 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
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
from app.agents.dag import (
    ANALYSIS_BUDGET,
    ANALYSIS_ROLES,
    DB_ROLE_BY_CODE,
    SCENE_ACTIVE_ROLES,
    build_dag,
    build_replan_dag,
)
from app.agents.messaging import message_dedup_key, validate_message
from app.domain.errors import AppError, ErrorCode
from app.domain.ids import is_valid_env_id, is_valid_tenant_id, is_valid_user_id
from app.identity.service import IdentityService
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.knowledge import KnowledgeService
from app.query.nl2cypher import NL2CypherService
from app.query.nl2sql import NL2SQLService
from app.tools.gateway import ToolGateway
from app.tools.handlers import build_default_handlers
from app.tools.models import ToolContext
from app.tools.registry import ToolRegistry
from services.supply.service import SupplyService
from services.operations.service import OperationsService
from app.agents.engine.compat import TradeServiceProxy


class PersistenceMixin:
    def _conn(self):
        return business_connect("intel", self.database, autocommit=True, dict_cursor=True)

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

    def _insert_task(
        self, analysis_id: str, request: AnalysisRequest, mode: str,
        snapshot: dict[str, Any] | None, now: datetime,
        budget_payload: dict[str, Any] | None = None,
    ) -> None:
        budget_json = budget_payload if budget_payload is not None else {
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

    def _budget_payload(self, state: dict[str, Any]) -> dict[str, Any]:
        model_calls = list(state.get("model_calls") or [])
        route = state.get("route") or {}
        return {
            "limits": dict(ANALYSIS_BUDGET),
            "requested_mode": state["mode"],
            "effective_mode": "rule" if state.get("degraded") else state["mode"],
            "scene": state["request"].scene,
            "route_source": route.get("route_source"),
            "route": {
                key: route.get(key)
                for key in ("scene", "route_source", "confidence", "rationale", "fallback_reason")
            } if route else None,
            "used": state["budget"].snapshot(),
            "tokens": state["tokens"],
            "max_replans": ANALYSIS_BUDGET["max_replans"],
            "replans_used": int(state.get("replans_used", 0)),
            "model_calls": model_calls,
            "model_usage": self._model_usage(model_calls),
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
