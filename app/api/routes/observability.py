# -*- coding: utf-8 -*-
"""M17 /metrics endpoint: Prometheus text exposition plus optional Bearer auth."""
from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.api.errors import envelope, trace_id_for
from app.infrastructure.db import business_connect
from app.infrastructure.metrics import format_metric_family, render_prometheus

router = APIRouter()


def _grouped(conn, sql: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql)
        return list(cur.fetchall())


def _collect_gauge_families(intel_conn, control_conn) -> list[tuple[str, str, list[tuple[dict, float]]]]:
    specs = [
        (
            "asa_analysis_tasks", "Analysis tasks by status and mode.",
            intel_conn,
            "SELECT status, mode, COUNT(*) AS c FROM analysis_tasks "
            "GROUP BY status, mode ORDER BY status, mode",
            ("status", "mode"),
        ),
        (
            "asa_runs", "Control runs by status and active flag.",
            control_conn,
            "SELECT status, active, COUNT(*) AS c FROM runs "
            "GROUP BY status, active ORDER BY status, active",
            ("status", "active"),
        ),
        (
            "asa_gates", "Approval gates by kind and status.",
            control_conn,
            "SELECT kind, status, COUNT(*) AS c FROM gates "
            "GROUP BY kind, status ORDER BY kind, status",
            ("kind", "status"),
        ),
        (
            "asa_executions", "Control executions by state and verify_state.",
            control_conn,
            "SELECT state, verify_state, COUNT(*) AS c FROM executions "
            "GROUP BY state, verify_state ORDER BY state, verify_state",
            ("state", "verify_state"),
        ),
        (
            "asa_alerts", "Alerts by lifecycle status.",
            intel_conn,
            "SELECT status, COUNT(*) AS c FROM alerts GROUP BY status ORDER BY status",
            ("status",),
        ),
        (
            "asa_analysis_snapshots", "Analysis snapshots by status.",
            intel_conn,
            "SELECT status, COUNT(*) AS c FROM analysis_snapshots GROUP BY status ORDER BY status",
            ("status",),
        ),
        (
            "asa_graph_projections", "Graph projections by status.",
            intel_conn,
            "SELECT status, COUNT(*) AS c FROM graph_projections GROUP BY status ORDER BY status",
            ("status",),
        ),
        (
            "asa_quality_issues", "Quality issues by status.",
            intel_conn,
            "SELECT status, COUNT(*) AS c FROM quality_issues GROUP BY status ORDER BY status",
            ("status",),
        ),
        (
            "asa_mutation_receipts", "Idempotent mutation receipts by status.",
            control_conn,
            "SELECT status, COUNT(*) AS c FROM mutation_receipts GROUP BY status ORDER BY status",
            ("status",),
        ),
    ]
    families: list[tuple[str, str, list[tuple[dict, float]]]] = []
    for name, help_text, conn, sql, label_cols in specs:
        rows = _grouped(conn, sql)
        samples = [
            ({col: row[col] for col in label_cols}, float(row["c"]))
            for row in rows
        ]
        families.append((name, help_text, samples))
    return families


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request):  # noqa: ANN001
    state = request.app.state
    trace = trace_id_for(request)
    token = (os.environ.get("ASA_METRICS_TOKEN") or "").strip()
    runtime_env = (os.environ.get("ASA_ENV") or "dev").strip().lower()
    auth_header = request.headers.get("authorization") or ""
    if token:
        expected = f"Bearer {token}"
        if not hmac.compare_digest(auth_header, expected):
            resp = envelope(
                "UNAUTHORIZED", "metrics bearer token required",
                status_code=401, trace_id=trace,
            )
            resp.headers["WWW-Authenticate"] = "Bearer"
            return resp
    elif runtime_env in {"prod", "production"}:
        return envelope(
            "METRICS_TOKEN_NOT_CONFIGURED",
            "ASA_METRICS_TOKEN must be configured in production",
            status_code=503, trace_id=trace,
        )

    intel = None
    control = None
    try:
        intel = business_connect("intel", state.database, autocommit=True, dict_cursor=True)
        control = business_connect("control", state.control_database, autocommit=True, dict_cursor=True)
        families = _collect_gauge_families(intel, control)
    except Exception:  # noqa: BLE001 - expose 503 envelope instead of partial metrics
        return envelope(
            "SERVICE_UNAVAILABLE", "metrics dependencies are not ready",
            status_code=503, trace_id=trace,
        )
    finally:
        if intel is not None:
            intel.close()
        if control is not None:
            control.close()

    parts = [render_prometheus().rstrip("\n")]
    for name, help_text, samples in families:
        parts.append(format_metric_family(name, "gauge", help_text, samples))
    body = "\n".join(parts) + "\n"
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")


__all__ = ["router"]