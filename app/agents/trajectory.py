# -*- coding: utf-8 -*-
"""M7-T3 collaboration trajectory read model (plan-version partitioned)."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import make_id


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _duration_ms(start: Any, end: Any) -> int | None:
    if isinstance(start, datetime) and isinstance(end, datetime):
        return max(0, int((end - start).total_seconds() * 1000))
    return None


class TrajectoryService:
    def __init__(self, intel_database: str | None = None, control_database: str | None = None) -> None:
        self.intel_database = intel_database
        self.control_database = control_database

    def _connect(self):
        return business_connect("intel", self.intel_database, autocommit=True, dict_cursor=True)

    def analysis_trace(self, analysis_id: str) -> dict[str, Any]:
        if not isinstance(analysis_id, str) or not analysis_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "analysis_id is required")
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,))
                task = cur.fetchone()
                if task is None:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "analysis not found")
                cur.execute(
                    "SELECT analysis_id, plan_version, dag_json, reason, created_at FROM analysis_plans "
                    "WHERE analysis_id=%s ORDER BY plan_version ASC", (analysis_id,),
                )
                plan_rows = list(cur.fetchall())
                cur.execute(
                    "SELECT * FROM task_nodes WHERE analysis_id=%s ORDER BY plan_version ASC, node_id ASC",
                    (analysis_id,),
                )
                node_rows = list(cur.fetchall())
                cur.execute(
                    "SELECT * FROM agent_messages WHERE analysis_id=%s ORDER BY plan_version ASC, seq ASC",
                    (analysis_id,),
                )
                message_rows = list(cur.fetchall())
                cur.execute(
                    "SELECT * FROM agent_artifacts WHERE analysis_id=%s ORDER BY plan_version ASC, created_at ASC, artifact_id ASC",
                    (analysis_id,),
                )
                artifact_rows = list(cur.fetchall())
                cur.execute(
                    "SELECT * FROM evidence_refs WHERE analysis_id=%s ORDER BY created_at ASC, evidence_id ASC",
                    (analysis_id,),
                )
                evidence_rows = list(cur.fetchall())
                cur.execute(
                    "SELECT * FROM analysis_reports WHERE analysis_id=%s ORDER BY created_at ASC, report_id ASC",
                    (analysis_id,),
                )
                report_rows = list(cur.fetchall())
                cur.execute(
                    "SELECT * FROM query_audits WHERE analysis_id=%s ORDER BY executed_at ASC, query_id ASC",
                    (analysis_id,),
                )
                audit_rows = list(cur.fetchall())
                report_ids = [r["report_id"] for r in report_rows]
                claim_rows: list[dict[str, Any]] = []
                if report_ids:
                    placeholders = ",".join(["%s"] * len(report_ids))
                    cur.execute(
                        f"SELECT * FROM report_claims WHERE report_id IN ({placeholders}) "
                        "ORDER BY report_id ASC, seq ASC", tuple(report_ids),
                    )
                    claim_rows = list(cur.fetchall())
        finally:
            conn.close()

        budget = _json(task.get("budget_json")) or {}
        plan_versions = [int(p["plan_version"]) for p in plan_rows]
        latest_version = int(task.get("plan_version") or (plan_versions[-1] if plan_versions else 1))
        latest_version = max(latest_version, plan_versions[-1]) if plan_versions else latest_version

        def report_plan_version(report_id: str) -> int:
            for pv in plan_versions:
                if make_id("RPT-", analysis_id, pv) == report_id:
                    return pv
            return latest_version

        plans_by_version: dict[int, dict[str, Any]] = {}
        for row in plan_rows:
            pv = int(row["plan_version"])
            plans_by_version[pv] = {
                "plan_version": pv,
                "reason": row.get("reason"),
                "created_at": _iso(row.get("created_at")),
                "dag": _json(row.get("dag_json")) or {},
                "nodes": {},
                "messages": [],
                "artifacts": [],
            }
        for pv in sorted({int(n["plan_version"]) for n in node_rows}
                          | {int(m["plan_version"]) for m in message_rows}
                          | {int(a["plan_version"]) for a in artifact_rows}):
            plans_by_version.setdefault(pv, {
                "plan_version": pv, "reason": None, "created_at": None, "dag": {},
                "nodes": {}, "messages": [], "artifacts": [],
            })

        for n in node_rows:
            pv = int(n["plan_version"])
            role = n["agent_role"]
            plans_by_version[pv]["nodes"][role] = {
                "node_id": n["node_id"], "plan_version": pv, "agent_role": role,
                "scene": n["scene"], "status": n["status"], "skip_reason": n.get("skip_reason"),
                "result_digest": n.get("result_digest"), "error_code": n.get("error_code"),
                "started_at": _iso(n.get("started_at")), "ended_at": _iso(n.get("ended_at")),
                "duration_ms": _duration_ms(n.get("started_at"), n.get("ended_at")),
            }
        for m in message_rows:
            pv = int(m["plan_version"])
            plans_by_version[pv]["messages"].append({
                "msg_id": m["msg_id"], "plan_version": pv, "seq": int(m["seq"]),
                "from_role": m["from_role"], "to_role": m["to_role"],
                "message_type": m["message_type"], "payload": _json(m.get("payload_json")) or {},
                "created_at": _iso(m.get("created_at")),
            })
        for a in artifact_rows:
            pv = int(a["plan_version"])
            plans_by_version[pv]["artifacts"].append({
                "artifact_id": a["artifact_id"], "plan_version": pv, "kind": a["kind"],
                "producer_role": a["producer_role"], "payload": _json(a.get("payload_json")) or {},
                "digest": a["digest"], "created_at": _iso(a.get("created_at")),
            })

        reports = [{
            "report_id": r["report_id"], "plan_version": report_plan_version(r["report_id"]),
            "snapshot_id": r["snapshot_id"], "status": r["status"], "summary": r["summary"],
            "created_at": _iso(r.get("created_at")), "updated_at": _iso(r.get("updated_at")),
        } for r in report_rows]
        claims = [{
            "claim_id": c["claim_id"], "report_id": c["report_id"], "seq": int(c["seq"]),
            "claim_type": c["claim_type"], "claim_text": c["claim_text"],
            "evidence_ids": _json(c.get("evidence_ids_json")) or [],
            "scope": _json(c.get("scope_json")) or {}, "created_at": _iso(c.get("created_at")),
        } for c in claim_rows]
        evidence_refs = [{
            "evidence_id": e["evidence_id"], "owner_type": e["owner_type"], "owner_id": e["owner_id"],
            "source_type": e["source_type"], "source_id": e["source_id"],
            "source_version": e["source_version"], "excerpt": e.get("excerpt"),
            "valid": bool(e.get("valid")), "created_at": _iso(e.get("created_at")),
        } for e in evidence_rows]
        query_audits = [{
            "query_id": q["query_id"], "query_type": q["query_type"], "plan": _json(q.get("plan_json")) or {},
            "compiled_query": q["compiled_query"], "lineage": _json(q.get("lineage_json")) or {},
            "row_count": int(q["row_count"]), "status": q["status"],
            "error_code": q.get("error_code"), "executed_at": _iso(q.get("executed_at")),
        } for q in audit_rows]

        return {
            "analysis_id": analysis_id,
            "tenant_id": task["tenant_id"], "env_id": task["env_id"], "user_id": task["user_id"],
            "session_id": task.get("session_id"), "run_id": task.get("run_id"),
            "question": task["question"], "status": task["status"], "mode": task["mode"],
            "plan_version": latest_version,
            "snapshot_id": task.get("snapshot_id"), "report_id": task.get("report_id"),
            "created_at": _iso(task.get("created_at")), "finished_at": _iso(task.get("finished_at")),
            "plans": [plans_by_version[pv] for pv in sorted(plans_by_version)],
            "reports": reports, "claims": claims, "evidence_refs": evidence_refs,
            "query_audits": query_audits, "budget": budget,
        }