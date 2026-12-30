# -*- coding: utf-8 -*-
"""M18 integration: JWT login/me/refresh rotation/replay revocation/logout/rate-limit."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.identity.auth import hash_password, verify_password
from tests.conftest import connect_root

SECRET = "m18-test-secret-" + "x" * 30


@pytest.fixture()
def auth_db(topology):
    db = topology["intel"]["test_name"]
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM auth_refresh_tokens")
            cur.execute("DELETE FROM auth_login_attempts")
            cur.execute(
                "SELECT username, password_hash FROM auth_credentials WHERE username='u-2001'"
            )
            existing = cur.fetchone()
            if existing is None:
                cur.execute(
                    "INSERT INTO auth_credentials (credential_id, tenant_id, user_id, username, "
                    " password_hash, status, created_at, updated_at) "
                    "VALUES ('CRED-U-2001','TNT-000001','U-2001','u-2001',%s,'ACTIVE',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3))",
                    (hash_password("asa-demo-pass", iterations=1000),),
                )
            else:
                assert verify_password("asa-demo-pass", existing[1])
        yield db
    finally:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM auth_refresh_tokens")
            cur.execute("DELETE FROM auth_login_attempts")
    conn.close()


def _jwt_client(monkeypatch, topology) -> TestClient:
    monkeypatch.setenv("ASA_AUTH_MODE", "jwt")
    monkeypatch.setenv("ASA_JWT_SECRET", SECRET)
    monkeypatch.delenv("ASA_ENV", raising=False)
    monkeypatch.delenv("ASA_APP_ENV", raising=False)
    app = create_app(
        database=topology["intel"]["test_name"],
        control_database=topology["control"]["test_name"],
    )
    return TestClient(app)


def test_login_me_refresh_rotation_replay_and_logout(monkeypatch, topology, auth_db):
    client = _jwt_client(monkeypatch, topology)
    config = client.get("/api/v1/auth/config")
    assert config.status_code == 200 and config.json()["mode"] == "jwt"

    wrong = client.post(
        "/api/v1/auth/login",
        json={"username": "u-2001", "password": "wrong-pass"},
        headers={"X-Forwarded-For": "198.51.100.1"},
    )
    assert wrong.status_code == 401 and wrong.json()["error_code"] == "UNAUTHORIZED"

    login = client.post(
        "/api/v1/auth/login",
        json={"username": "u-2001", "password": "asa-demo-pass"},
        headers={"X-Forwarded-For": "198.51.100.1"},
    )
    assert login.status_code == 200
    body = login.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] > 0
    assert body["principal"]["user_id"] == "U-2001"
    assert body["principal"]["tenant_id"] == "TNT-000001"
    assert body["principal"]["env_id"] == "ENV-000001"
    assert "_refresh_token" not in body
    set_cookie = login.headers.get("set-cookie", "").lower()
    assert "asa_refresh=" in set_cookie and "httponly" in set_cookie
    assert "samesite=strict" in set_cookie and "path=/api/v1/auth" in set_cookie
    old_refresh = login.cookies.get("asa_refresh")
    assert old_refresh

    bearer = {"Authorization": f"Bearer {body['access_token']}"}
    me = client.get("/api/v1/auth/me", headers=bearer)
    assert me.status_code == 200 and me.json()["principal"]["user_id"] == "U-2001"
    dev_headers = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
    assert client.get("/api/v1/workbench/overview", headers=dev_headers).status_code == 401

    refreshed = client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200
    new_body = refreshed.json()
    assert new_body["principal"]["user_id"] == "U-2001"
    new_refresh = refreshed.cookies.get("asa_refresh")
    assert new_refresh and new_refresh != old_refresh
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_body['access_token']}"}).status_code == 200

    # Replay of the consumed refresh token revokes the whole family.
    replay_client = TestClient(client.app)
    replay_client.cookies.set("asa_refresh", old_refresh)
    replay = replay_client.post("/api/v1/auth/refresh")
    assert replay.status_code == 401
    revoked = client.post("/api/v1/auth/refresh")
    assert revoked.status_code == 401

    # Fresh login, then logout revokes its refresh token too.
    fresh = TestClient(client.app)
    login2 = fresh.post(
        "/api/v1/auth/login",
        json={"username": "u-2001", "password": "asa-demo-pass"},
        headers={"X-Forwarded-For": "198.51.100.2"},
    )
    assert login2.status_code == 200
    refresh2 = login2.cookies.get("asa_refresh")
    logout = fresh.post("/api/v1/auth/logout")
    assert logout.status_code == 200 and logout.json()["ok"] is True
    after_logout = TestClient(client.app)
    after_logout.cookies.set("asa_refresh", refresh2)
    assert after_logout.post("/api/v1/auth/refresh").status_code == 401


def test_login_failure_rate_limit_locks_after_five_attempts(monkeypatch, topology, auth_db):
    client = _jwt_client(monkeypatch, topology)
    headers = {"X-Forwarded-For": "203.0.113.77"}
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "u-2001", "password": "bad-password"},
            headers=headers,
        )
        assert response.status_code == 401
    locked = client.post(
        "/api/v1/auth/login",
        json={"username": "u-2001", "password": "asa-demo-pass"},
        headers=headers,
    )
    assert locked.status_code == 429 and locked.json()["error_code"] == "BUDGET_EXHAUSTED"


def test_dev_mode_remains_default_and_headers_still_work(monkeypatch, topology, auth_db):
    monkeypatch.delenv("ASA_AUTH_MODE", raising=False)
    monkeypatch.delenv("ASA_ENV", raising=False)
    app = create_app(
        database=topology["intel"]["test_name"],
        control_database=topology["control"]["test_name"],
    )
    client = TestClient(app)
    assert client.get("/api/v1/auth/config").json()["mode"] == "dev"
    me = client.get(
        "/api/v1/auth/me",
        headers={"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"},
    )
    assert me.status_code == 200 and me.json()["principal"]["user_id"] == "U-2001"
