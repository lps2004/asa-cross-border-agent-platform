# -*- coding: utf-8 -*-
"""M17 contract: /metrics Prometheus text, Bearer auth and production 503 guard."""
from __future__ import annotations

import pymysql
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.worker import AnalysisWorker
from app.infrastructure.metrics import get_counter, reset_metrics
from scripts import _env


@pytest.fixture(autouse=True)
def _clean_metrics():
    reset_metrics()
    yield
    reset_metrics()


def _graph_projection_counts(topology) -> dict[str, int]:
    kw = _env.mysql_root_config()
    kw["database"] = topology["intel"]["test_name"]
    conn = pymysql.connect(
        autocommit=True, cursorclass=pymysql.cursors.DictCursor, **kw,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*) AS c FROM graph_projections GROUP BY status")
            return {row["status"]: int(row["c"]) for row in cur.fetchall()}
    finally:
        conn.close()


def _client(topology, m4_env):
    worker = AnalysisWorker(start_background=False)
    app = create_app(
        database=topology["intel"]["test_name"],
        control_database=m4_env["control_db"],
        analysis_worker=worker,
    )
    return worker, app


def test_metrics_exposes_prometheus_text_and_http_counters(topology, m4_env):
    worker, app = _client(topology, m4_env)
    try:
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/api/v1/definitely-not-a-route").status_code == 404
            resp = client.get("/metrics")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/plain; version=0.0.4")
        body = resp.text
        assert "# TYPE asa_http_requests_total counter" in body
        assert 'asa_http_requests_total{method="GET",path="/health",status="200"}' in body
        assert 'asa_http_request_duration_seconds_count{method="GET",path="/health",status="200"}' in body
        assert 'asa_http_requests_total{method="GET",path="unmatched",status="404"}' in body
        for family in (
            "asa_analysis_tasks", "asa_runs", "asa_gates", "asa_executions", "asa_alerts",
            "asa_analysis_snapshots", "asa_graph_projections", "asa_quality_issues",
            "asa_mutation_receipts",
        ):
            assert f"# TYPE {family} gauge" in body
        graph_counts = _graph_projection_counts(topology)
        for status, count in graph_counts.items():
            assert f'asa_graph_projections{{status="{status}"}} {count}' in body, (status, count)
        if not graph_counts:
            assert "asa_graph_projections{" not in body
        assert get_counter(
            "asa_http_requests_total", method="GET", path="/health", status="200",
        ) == 1
    finally:
        worker.shutdown(wait=True)


def test_metrics_bearer_auth_and_production_token_guard(monkeypatch, topology, m4_env):
    worker, app = _client(topology, m4_env)
    try:
        monkeypatch.setenv("ASA_METRICS_TOKEN", "m17-metrics-secret")
        with TestClient(app) as client:
            missing = client.get("/metrics")
            wrong = client.get("/metrics", headers={"Authorization": "Bearer wrong"})
            ok = client.get("/metrics", headers={"Authorization": "Bearer m17-metrics-secret"})
        assert missing.status_code == 401
        assert missing.headers.get("WWW-Authenticate") == "Bearer"
        assert missing.json()["error_code"] == "UNAUTHORIZED"
        assert wrong.status_code == 401
        assert ok.status_code == 200 and "asa_http_requests_total" in ok.text

        monkeypatch.delenv("ASA_METRICS_TOKEN", raising=False)
        monkeypatch.setenv("ASA_ENV", "production")
        with TestClient(app) as client:
            guarded = client.get("/metrics")
        assert guarded.status_code == 503
        assert guarded.json()["error_code"] == "METRICS_TOKEN_NOT_CONFIGURED"

        monkeypatch.setenv("ASA_ENV", "dev")
        with TestClient(app) as client:
            dev_ok = client.get("/metrics")
        assert dev_ok.status_code == 200
    finally:
        worker.shutdown(wait=True)


def test_metrics_database_failure_returns_503_envelope(monkeypatch, topology, m4_env):
    import app.api.routes.observability as obs

    def _boom(*args, **kwargs):
        raise RuntimeError("database down")

    monkeypatch.delenv("ASA_METRICS_TOKEN", raising=False)
    monkeypatch.setenv("ASA_ENV", "dev")
    monkeypatch.setattr(obs, "business_connect", _boom)
    worker, app = _client(topology, m4_env)
    try:
        with TestClient(app) as client:
            resp = client.get("/metrics")
        assert resp.status_code == 503
        body = resp.json()
        assert set(body) == {"error_code", "message", "trace_id"}
        assert body["error_code"] == "SERVICE_UNAVAILABLE"
    finally:
        worker.shutdown(wait=True)