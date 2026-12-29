# -*- coding: utf-8 -*-
"""M7-T6 governance data-health read model."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import AuthContext, require_auth
from app.infrastructure.db import business_connect
from app.quality.service import QualityService

router = APIRouter(prefix="/api/v1", tags=["governance"])


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


@router.get("/quality/health")
def quality_health(ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    tenant_id = ctx.principal.tenant_id
    env_id = ctx.env_id
    quality = QualityService(database=ctx.runtime.database)
    coverage = quality.coverage_report(tenant_id, env_id)
    blocking = quality.blocking_issues(tenant_id, env_id)

    conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT snapshot_id, version, hash, status, as_of, created_at FROM analysis_snapshots "
                "WHERE tenant_id=%s AND env_id=%s ORDER BY created_at DESC, version DESC LIMIT 1",
                (tenant_id, env_id),
            )
            snap = cur.fetchone()
            cur.execute(
                "SELECT job_id, connector_id, data_domain, filename, status, total_rows, processed_rows, "
                " inserted_rows, unchanged_rows, invalid_rows, errors_json, created_at, updated_at, finished_at "
                "FROM import_jobs WHERE tenant_id=%s AND env_id=%s ORDER BY created_at DESC, job_id DESC LIMIT 10",
                (tenant_id, env_id),
            )
            job_rows = list(cur.fetchall())
    finally:
        conn.close()

    latest_snapshot = None
    if snap is not None:
        latest_snapshot = {
            "snapshot_id": snap["snapshot_id"], "version": int(snap["version"]),
            "hash": snap["hash"], "status": snap["status"],
            "as_of": _iso(snap["as_of"]), "created_at": _iso(snap["created_at"]),
        }
    import_jobs = [{
        "job_id": j["job_id"], "connector_id": j["connector_id"], "data_domain": j["data_domain"],
        "filename": j["filename"], "status": j["status"],
        "total_rows": int(j["total_rows"]), "processed_rows": int(j["processed_rows"]),
        "inserted_rows": int(j["inserted_rows"]), "unchanged_rows": int(j["unchanged_rows"]),
        "invalid_rows": int(j["invalid_rows"]), "errors": _json(j.get("errors_json")),
        "created_at": _iso(j.get("created_at")), "updated_at": _iso(j.get("updated_at")),
        "finished_at": _iso(j.get("finished_at")),
    } for j in job_rows]

    freshness = {
        domain: {
            "last_source_updated_at": report.get("last_source_updated_at"),
            "last_observed_at": report.get("last_observed_at"),
            "fresh": report.get("fresh"),
        }
        for domain, report in coverage.items()
    } if isinstance(coverage, dict) else {}
    return {
        "tenant_id": tenant_id, "env_id": env_id,
        "blocked": bool(blocking), "blocking_issues": blocking,
        "coverage": coverage,
        "latest_snapshot": latest_snapshot,
        "import_jobs": import_jobs,
        "freshness": freshness,
    }