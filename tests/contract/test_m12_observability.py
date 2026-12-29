# -*- coding: utf-8 -*-
"""M12 contract: app version source, structured request logs and ready checks."""
from __future__ import annotations

import logging
import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.worker import AnalysisWorker


def _project_version() -> str:
    root = Path(__file__).resolve().parents[2]
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def test_app_version_matches_pyproject():
    worker = AnalysisWorker(start_background=False)
    try:
        app = create_app(analysis_worker=worker)
        assert app.version == _project_version()
        assert app.version != "0.3-m7"
    finally:
        worker.shutdown(wait=True)


def test_request_log_and_trace_header_are_emitted(caplog):
    worker = AnalysisWorker(start_background=False)
    try:
        app = create_app(analysis_worker=worker)
        with caplog.at_level(logging.INFO, logger="asa.api"):
            with TestClient(app) as client:
                response = client.get("/health")
        assert response.status_code == 200
        trace_id = response.headers.get("X-Trace-Id")
        assert trace_id
        records = [r for r in caplog.records if r.name == "asa.api" and "http_request" in r.getMessage()]
        assert records
        record = records[-1]
        assert getattr(record, "trace_id", None) == trace_id
        assert getattr(record, "method", None) == "GET"
        assert getattr(record, "path", None) == "/health"
        assert getattr(record, "status", None) == 200
        assert isinstance(getattr(record, "latency_ms", None), float)
        assert getattr(record, "latency_ms", -1) >= 0
    finally:
        worker.shutdown(wait=True)


def test_ready_includes_compatible_checks_and_keeps_503_envelope(monkeypatch):
    import app.api.main as main

    worker = AnalysisWorker(start_background=False)
    try:
        def _boom(*args, **kwargs):
            raise RuntimeError("database down")

        monkeypatch.setattr(main, "business_connect", _boom)
        app = create_app(control_database="control_unused", analysis_worker=worker)
        with TestClient(app) as client:
            failed = client.get("/ready")
        assert failed.status_code == 503
        body = failed.json()
        assert set(body) == {"error_code", "message", "trace_id"}
        assert body["error_code"] == "SERVICE_UNAVAILABLE"
    finally:
        worker.shutdown(wait=True)


def test_ready_success_exposes_dependency_checks(topology, m4_env):
    worker = AnalysisWorker(start_background=False)
    try:
        app = create_app(
            database=topology["intel"]["test_name"],
            control_database=m4_env["control_db"],
            analysis_worker=worker,
        )
        with TestClient(app) as client:
            response = client.get("/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["database"] == "ok"
        assert body["reports"] == "readable"
        assert body["checks"] == {"intel": "ok", "control": "ok", "analysis_reports": "ok"}
    finally:
        worker.shutdown(wait=True)