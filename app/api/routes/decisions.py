# -*- coding: utf-8 -*-
"""M7-T6 decision/observation read models: alerts, proposals, observations."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import AuthContext, require_auth
from app.decisions.alerts import AlertService
from app.decisions.proposals import ProposalService
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect

router = APIRouter(prefix="/api/v1", tags=["decisions"])


def _decode(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else value


@router.get("/alerts")
def list_alerts(
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    if status is not None and status not in {"OPEN", "CLAIMED", "CLOSED"}:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid alert status")
    conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            sql = "SELECT * FROM alerts WHERE tenant_id=%s AND env_id=%s"
            params: list[Any] = [ctx.principal.tenant_id, ctx.env_id]
            if status is not None:
                sql += " AND status=%s"
                params.append(status)
            sql += " ORDER BY created_at DESC, alert_id DESC LIMIT %s"
            params.append(int(limit))
            cur.execute(sql, tuple(params))
            rows = list(cur.fetchall())
    finally:
        conn.close()
    items = []
    for r in rows:
        item = dict(r)
        for key in ("claimed_at", "closed_at", "created_at"):
            item[key] = _iso(item.get(key))
        items.append(item)
    return {"items": items, "count": len(items)}


@router.post("/alerts/{alert_id}/claim")
def claim_alert(alert_id: str, request: Request, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    svc = AlertService(database=ctx.runtime.database)
    alert = svc.claim(
        alert_id, tenant_id=ctx.principal.tenant_id, env_id=ctx.env_id,
        claimed_by=ctx.principal.user_id, trace_id=getattr(request.state, "trace_id", None),
    )
    return {"alert": alert}


@router.post("/alerts/{alert_id}/close")
def close_alert(alert_id: str, request: Request, ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    svc = AlertService(database=ctx.runtime.database)
    alert = svc.close(
        alert_id, tenant_id=ctx.principal.tenant_id, env_id=ctx.env_id,
        actor=ctx.principal.user_id, trace_id=getattr(request.state, "trace_id", None),
    )
    return {"alert": alert}


@router.get("/proposals/{proposal_id}")
def get_proposal(
    proposal_id: str,
    version: int | None = Query(default=None, ge=1),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    svc = ProposalService(database=ctx.runtime.database)
    proposal = svc.get(
        proposal_id, tenant_id=ctx.principal.tenant_id, env_id=ctx.env_id, version=version,
    )
    versions = svc.list_versions(proposal_id, tenant_id=ctx.principal.tenant_id, env_id=ctx.env_id)
    params = proposal.get("params_json") or {}
    return {
        "proposal": proposal,
        "versions": versions,
        "candidates": params.get("candidates") or [],
        "selected_candidate_id": params.get("selected_candidate_id"),
        "snapshot_id": proposal.get("snapshot_id"),
    }


@router.get("/observations")
def list_observations(
    status: str | None = Query(default=None),
    change_id: str | None = Query(default=None),
    proposal_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    if status is not None and status not in {"PENDING_DATA", "OBSERVED"}:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid observation status")
    conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            sql = "SELECT * FROM effect_records WHERE tenant_id=%s AND env_id=%s"
            params: list[Any] = [ctx.principal.tenant_id, ctx.env_id]
            if status is not None:
                sql += " AND status=%s"
                params.append(status)
            if change_id is not None:
                sql += " AND change_id=%s"
                params.append(change_id)
            if proposal_id is not None:
                sql += " AND proposal_id=%s"
                params.append(proposal_id)
            sql += " ORDER BY created_at DESC, effect_id DESC LIMIT %s"
            params.append(int(limit))
            cur.execute(sql, tuple(params))
            rows = list(cur.fetchall())
    finally:
        conn.close()
    items = []
    for r in rows:
        items.append({
            "effect_id": r["effect_id"], "tenant_id": r["tenant_id"], "env_id": r["env_id"],
            "proposal_id": r.get("proposal_id"), "change_id": r.get("change_id"),
            "metric_key": r["metric_key"],
            "baseline": _decode(r.get("baseline_json")),
            "window": _decode(r.get("window_json")),
            "observed": _decode(r.get("observed_json")),
            "confounders": _decode(r.get("confounders_json")),
            "status": r["status"], "created_at": _iso(r.get("created_at")),
        })
    return {"items": items, "count": len(items)}