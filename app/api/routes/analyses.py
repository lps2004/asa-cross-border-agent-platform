# -*- coding: utf-8 -*-
"""M7-T5 analysis submission/query/report/evidence/collaboration/SSE endpoints."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import AuthContext, require_auth
from app.api.worker import AnalysisWorker
from app.agents.trajectory import TrajectoryService
from app.domain.errors import AppError, ErrorCode
from app.execution.event_log import EventLog
from app.infrastructure.db import business_connect

router = APIRouter(prefix="/api/v1", tags=["analyses"])


class AnalysisSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)
    warehouse_id: str
    scene: str | None = None
    mode: str | None = None
    sku_ids: list[str] = Field(default_factory=list)
    as_of: str | None = None
    knowledge_query: str | None = None
    session_id: str | None = None


def _parse_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _task_scene(row: dict[str, Any]) -> str | None:
    scene = row.get("scene")
    if isinstance(scene, str):
        return scene
    budget = _parse_json(row.get("budget_json"))
    if isinstance(budget, dict):
        scene = budget.get("scene")
        if isinstance(scene, str):
            return scene
    return None


def _effective_mode(task: dict[str, Any], budget: Any) -> str:
    if isinstance(budget, dict) and isinstance(budget.get("effective_mode"), str):
        return budget["effective_mode"]
    return "rule" if task.get("status") == "DEGRADED" else str(task.get("mode") or "rule")


def _intel_conn(ctx: AuthContext):
    return business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)


def _control_conn(ctx: AuthContext):
    return business_connect("control", ctx.runtime.control_database, autocommit=True, dict_cursor=True)


def _scoped_task(cur, analysis_id: str, ctx: AuthContext) -> dict[str, Any]:
    cur.execute(
        "SELECT * FROM analysis_tasks WHERE analysis_id=%s AND tenant_id=%s AND env_id=%s AND user_id=%s",
        (analysis_id, ctx.principal.tenant_id, ctx.env_id, ctx.principal.user_id),
    )
    row = cur.fetchone()
    if row is None:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "analysis not found")
    return row


@router.post("/analyses", status_code=202)
def submit_analysis(
    body: AnalysisSubmitRequest,
    request: Request,
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    worker: AnalysisWorker = request.app.state.analysis_worker
    return worker.submit(ctx.principal, ctx.env_id, body.model_dump())


@router.get("/analyses")
def list_analyses(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    conn = _intel_conn(ctx)
    try:
        with conn.cursor() as cur:
            scope = (ctx.principal.tenant_id, ctx.env_id, ctx.principal.user_id)
            cur.execute(
                "SELECT COUNT(*) AS c FROM analysis_tasks WHERE tenant_id=%s AND env_id=%s AND user_id=%s",
                scope,
            )
            total = int(cur.fetchone()["c"])
            cur.execute(
                "SELECT at.analysis_id, at.tenant_id, at.env_id, at.user_id, at.session_id, at.run_id, "
                " at.question, at.status, at.mode, at.budget_json, at.plan_version, at.snapshot_id, "
                " at.report_id, at.created_at, at.finished_at, tn.scene AS scene "
                "FROM analysis_tasks at "
                "LEFT JOIN task_nodes tn ON tn.analysis_id=at.analysis_id "
                " AND tn.plan_version=at.plan_version AND tn.agent_role='coordinator' "
                "WHERE at.tenant_id=%s AND at.env_id=%s AND at.user_id=%s "
                "ORDER BY at.created_at DESC, at.analysis_id DESC LIMIT %s OFFSET %s",
                (*scope, limit, offset),
            )
            rows = list(cur.fetchall())
    finally:
        conn.close()
    items = [{
        "analysis_id": r["analysis_id"], "status": r["status"], "mode": r["mode"],
        "effective_mode": _effective_mode(r, _parse_json(r.get("budget_json")) or {}),
        "question": r["question"], "plan_version": int(r["plan_version"]),
        "scene": _task_scene(r),
        "session_id": r.get("session_id"), "run_id": r.get("run_id"),
        "snapshot_id": r.get("snapshot_id"), "report_id": r.get("report_id"),
        "created_at": _iso(r.get("created_at")), "finished_at": _iso(r.get("finished_at")),
    } for r in rows]
    return {"items": items, "count": len(items), "total": total, "limit": limit, "offset": offset}


@router.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    conn = _intel_conn(ctx)
    try:
        with conn.cursor() as cur:
            task = _scoped_task(cur, analysis_id, ctx)
            budget = _parse_json(task.get("budget_json")) or {}
            plan_version = int(task["plan_version"])
            cur.execute(
                "SELECT agent_role, status, skip_reason, error_code, started_at, ended_at, result_digest "
                "FROM task_nodes WHERE analysis_id=%s AND plan_version=%s "
                "ORDER BY FIELD(agent_role,'coordinator','evidence','replenishment','fulfillment','voc','contribution','synthesis','review')",
                (analysis_id, plan_version),
            )
            nodes = [{
                "agent_role": n["agent_role"], "status": n["status"],
                "skip_reason": n.get("skip_reason"), "error_code": n.get("error_code"),
                "started_at": _iso(n.get("started_at")), "ended_at": _iso(n.get("ended_at")),
                "result_digest": n.get("result_digest"),
            } for n in cur.fetchall()]
            cur.execute(
                "SELECT scene FROM task_nodes WHERE analysis_id=%s AND plan_version=%s AND agent_role='coordinator'",
                (analysis_id, plan_version),
            )
            scene_row = cur.fetchone()
            scene = scene_row.get("scene") if scene_row else None
            report = None
            if task.get("report_id"):
                cur.execute("SELECT report_id, status, summary FROM analysis_reports WHERE report_id=%s", (task["report_id"],))
                r = cur.fetchone()
                if r:
                    report = {"report_id": r["report_id"], "status": r["status"], "summary": r["summary"]}
            degraded_reason = budget.get("error_code") if task["status"] == "DEGRADED" else None
    finally:
        conn.close()
    return {
        "analysis_id": task["analysis_id"], "status": task["status"], "mode": task["mode"],
        "effective_mode": _effective_mode(task, budget),
        "question": task["question"], "plan_version": plan_version,
        "scene": scene or _task_scene(task),
        "snapshot_id": task.get("snapshot_id"), "report_id": task.get("report_id"),
        "session_id": task.get("session_id"), "run_id": task.get("run_id"),
        "created_at": _iso(task.get("created_at")), "finished_at": _iso(task.get("finished_at")),
        "summary": report["summary"] if report else "", "report": report,
        "degraded": task["status"] == "DEGRADED", "degraded_reason": degraded_reason,
        "nodes": nodes, "budget": budget,
    }


@router.get("/analyses/{analysis_id}/report")
def get_analysis_report(analysis_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    conn = _intel_conn(ctx)
    try:
        with conn.cursor() as cur:
            task = _scoped_task(cur, analysis_id, ctx)
            cur.execute(
                "SELECT report_id, analysis_id, snapshot_id, status, summary, created_at, updated_at "
                "FROM analysis_reports WHERE analysis_id=%s ORDER BY created_at DESC, report_id DESC LIMIT 1",
                (analysis_id,),
            )
            r = cur.fetchone()
            if r is None:
                raise AppError(ErrorCode.OBJECT_NOT_FOUND, "report not found")
            cur.execute("SELECT * FROM report_claims WHERE report_id=%s ORDER BY seq ASC", (r["report_id"],))
            claims = [{
                "claim_id": c["claim_id"], "report_id": c["report_id"], "seq": int(c["seq"]),
                "claim_type": c["claim_type"], "claim_text": c["claim_text"],
                "evidence_ids": _parse_json(c.get("evidence_ids_json")) or [],
                "scope": _parse_json(c.get("scope_json")) or {},
            } for c in cur.fetchall()]
            cur.execute(
                "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='ANALYSIS_REPORT' "
                "ORDER BY plan_version DESC, created_at DESC, artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            art = cur.fetchone()
            payload = _parse_json(art["payload_json"]) if art else {}
    finally:
        conn.close()
    return {
        "analysis_id": analysis_id,
        "report": {
            "report_id": r["report_id"], "status": r["status"], "summary": r["summary"],
            "created_at": _iso(r.get("created_at")), "updated_at": _iso(r.get("updated_at")),
            "payload": payload,
        },
        "claims": claims,
        "citations": payload.get("citations", []) if isinstance(payload, dict) else [],
        "task_status": task["status"], "plan_version": int(task["plan_version"]),
    }


@router.get("/analyses/{analysis_id}/evidence")
def get_analysis_evidence(analysis_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    conn = _intel_conn(ctx)
    try:
        with conn.cursor() as cur:
            _scoped_task(cur, analysis_id, ctx)
            cur.execute(
                "SELECT * FROM evidence_refs WHERE analysis_id=%s ORDER BY created_at ASC, evidence_id ASC",
                (analysis_id,),
            )
            evidence = [{
                "evidence_id": e["evidence_id"], "owner_type": e["owner_type"], "owner_id": e["owner_id"],
                "source_type": e["source_type"], "source_id": e["source_id"],
                "source_version": e["source_version"], "excerpt": e.get("excerpt"),
                "valid": bool(e.get("valid")), "created_at": _iso(e.get("created_at")),
            } for e in cur.fetchall()]
            cur.execute(
                "SELECT * FROM query_audits WHERE analysis_id=%s ORDER BY executed_at ASC, query_id ASC",
                (analysis_id,),
            )
            audits = [{
                "query_id": q["query_id"], "query_type": q["query_type"],
                "plan": _parse_json(q.get("plan_json")) or {},
                "compiled_query": q["compiled_query"], "lineage": _parse_json(q.get("lineage_json")) or {},
                "row_count": int(q["row_count"]), "status": q["status"],
                "error_code": q.get("error_code"), "executed_at": _iso(q.get("executed_at")),
            } for q in cur.fetchall()]
    finally:
        conn.close()
    return {"analysis_id": analysis_id, "evidence_refs": evidence, "query_audits": audits}


@router.get("/analyses/{analysis_id}/collaboration")
def get_analysis_collaboration(analysis_id: str, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    conn = _intel_conn(ctx)
    try:
        with conn.cursor() as cur:
            _scoped_task(cur, analysis_id, ctx)
    finally:
        conn.close()
    return TrajectoryService(
        intel_database=ctx.runtime.database, control_database=ctx.runtime.control_database,
    ).analysis_trace(analysis_id)


@router.get("/runs/{run_id}/events")
def stream_run_events(
    run_id: str,
    request: Request,
    ctx: AuthContext = Depends(require_auth),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    wait_s: float = Query(default=30.0, ge=0.1, le=60.0),
):
    conn = _control_conn(ctx)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT r.run_id, r.user_id, r.session_id, s.user_id AS session_user_id "
                "FROM runs r JOIN sessions s ON s.session_id=r.session_id WHERE r.run_id=%s",
                (run_id,),
            )
            run = cur.fetchone()
    finally:
        conn.close()
    if run is None:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "run not found")
    if run["user_id"] != ctx.principal.user_id or run["session_user_id"] != ctx.principal.user_id:
        raise AppError(ErrorCode.FORBIDDEN, "run belongs to another user")
    log = EventLog(control_database=ctx.runtime.control_database)
    frames = log.follow(run_id, last_event_id=last_event_id, timeout_s=wait_s)
    return StreamingResponse(
        frames, media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )