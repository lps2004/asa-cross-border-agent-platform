# -*- coding: utf-8 -*-
"""M7-T4 security tests: dev auth, tenant/env checks, forged identity and user scoping."""
from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient

from app.api.main import create_app
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_2002 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2002"}


def _client(topology, env) -> TestClient:
    return TestClient(create_app(database=topology["intel"]["test_name"], control_database=env["control_db"]))


def _seed_session(control_db: str, session_id: str, user_id: str) -> None:
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            now = datetime(2026, 12, 29, 10, 0, 0)
            cur.execute(
                "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) VALUES (%s,%s,%s,%s)",
                (session_id, user_id, now, now),
            )
    finally:
        conn.close()


def test_invalid_principal_wrong_tenant_and_wrong_env_are_rejected(topology, m4_env):
    client = _client(topology, m4_env)
    unknown_user = dict(H_2001, **{"X-User-Id": "U-9999"})
    assert client.get("/api/v1/workbench/overview", headers=unknown_user).status_code == 401
    # U-2001 belongs to tenant 1; presenting tenant 2 must fail authentication.
    cross_tenant = dict(H_2001, **{"X-Tenant-Id": "TNT-000002"})
    assert client.get("/api/v1/workbench/overview", headers=cross_tenant).status_code == 401
    # ENV-000003 belongs to tenant 2, not tenant 1.
    wrong_env = dict(H_2001, **{"X-Environment-Id": "ENV-000003"})
    r = client.get("/api/v1/workbench/overview", headers=wrong_env)
    assert r.status_code == 403 and r.json()["error_code"] == "FORBIDDEN"
    # Buyer U-2001 is only granted WH-US-01; WH-DE-01 is out of scope.
    out_of_scope = client.get("/api/v1/workbench/sessions?warehouse_id=WH-DE-01", headers=H_2001)
    assert out_of_scope.status_code == 403 and out_of_scope.json()["error_code"] == "FORBIDDEN"


def test_forged_query_identity_and_cross_user_sessions_are_blocked(topology, m4_env):
    control_db = m4_env["control_db"]
    _seed_session(control_db, "SES-T4-U2001", "U-2001")
    _seed_session(control_db, "SES-T4-U2002", "U-2002")
    client = _client(topology, m4_env)

    mine = client.get("/api/v1/workbench/sessions", headers=H_2001)
    assert mine.status_code == 200
    ids = [s["session_id"] for s in mine.json()["items"]]
    assert ids == ["SES-T4-U2001"]
    theirs = client.get("/api/v1/workbench/sessions", headers=H_2002)
    assert [s["session_id"] for s in theirs.json()["items"]] == ["SES-T4-U2002"]

    for query in ("user_id=U-2002", "tenant_id=TNT-000002", "env_id=ENV-000003"):
        resp = client.get(f"/api/v1/workbench/sessions?{query}", headers=H_2001)
        assert resp.status_code in (400, 403)
        assert resp.json()["error_code"] in ("FORBIDDEN", "INVALID_ARGUMENT")
    even_same = client.get("/api/v1/workbench/sessions?user_id=U-2001", headers=H_2001)
    assert even_same.status_code == 400
    assert "SES-T4-U2002" not in client.get("/api/v1/workbench/overview", headers=H_2001).text