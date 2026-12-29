# -*- coding: utf-8 -*-
"""M7-T4 contract tests: health/ready, workbench envelopes and error envelope."""
from __future__ import annotations

import os

from fastapi.testclient import TestClient

from app.api.main import create_app

HEADERS = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}


def _client(topology, env) -> TestClient:
    return TestClient(create_app(database=topology["intel"]["test_name"], control_database=env["control_db"]))


def test_health_ready_and_workbench_read_endpoints(topology, m4_env):
    client = _client(topology, m4_env)
    assert client.get("/health").json() == {"status": "ok"}
    ready = client.get("/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ready"
    assert ready.json()["model_mode"] == (os.environ.get("ASA_MODEL_MODE") or "rule").strip().lower()

    overview = client.get("/api/v1/workbench/overview", headers=HEADERS)
    assert overview.status_code == 200
    body = overview.json()
    assert body["user_id"] == "U-2001"
    for key in ("generated_at", "sessions", "trajectory", "approvals", "receipts", "verifications", "reconcile"):
        assert key in body
    assert overview.headers.get("X-Trace-Id")

    for path in ("sessions", "approvals", "receipts", "verifications"):
        resp = client.get(f"/api/v1/workbench/{path}", headers=HEADERS)
        assert resp.status_code == 200
        payload = resp.json()
        assert isinstance(payload["items"], list) and payload["count"] == len(payload["items"])
    rec = client.get("/api/v1/workbench/reconcile", headers=HEADERS)
    assert rec.status_code == 200 and isinstance(rec.json(), dict)


def test_missing_identity_and_not_found_use_error_envelope(topology, m4_env):
    client = _client(topology, m4_env)
    missing = client.get("/api/v1/workbench/overview")
    assert missing.status_code == 401
    err = missing.json()
    assert set(err) == {"error_code", "message", "trace_id"}
    assert err["error_code"] == "UNAUTHORIZED" and err["trace_id"]
    assert "Traceback" not in missing.text

    not_found = client.get("/api/v1/does-not-exist", headers=HEADERS)
    assert not_found.status_code == 404
    assert not_found.json()["error_code"] == "OBJECT_NOT_FOUND"
    assert "Traceback" not in not_found.text

    bad_limit = client.get("/api/v1/workbench/sessions?limit=0", headers=HEADERS)
    assert bad_limit.status_code == 400
    assert bad_limit.json()["error_code"] == "INVALID_ARGUMENT"