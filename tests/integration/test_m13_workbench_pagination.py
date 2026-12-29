# -*- coding: utf-8 -*-
"""M13-T3: workbench overview connection reuse and offset pagination."""
from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.execution.workbench import WorkbenchService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_2002 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2002"}


def _seed_sessions(control_db: str, user_id: str, count: int = 3) -> None:
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            for idx in range(count):
                cur.execute(
                    "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) VALUES (%s,%s,%s,%s)",
                    (f"SES-M13-{user_id}-{idx}", user_id,
                     datetime(2026, 12, 29, 10, 0, idx), datetime(2026, 12, 29, 10, 0, idx)),
                )
    finally:
        conn.close()


class _CountingWorkbench(WorkbenchService):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.connects = 0

    def _connect(self):
        self.connects += 1
        return super()._connect()


def test_snapshot_reuses_one_connection_and_paginates(m4_env):
    control_db = m4_env["control_db"]
    user_id = "U-M13-SVC"
    _seed_sessions(control_db, user_id, 3)
    svc = _CountingWorkbench(control_database=control_db)

    page1 = svc.snapshot(limit=2, include_reconcile=False, user_id=user_id, offset=0)
    assert svc.connects == 1
    assert [s["session_id"] for s in page1["sessions"]] == [
        "SES-M13-U-M13-SVC-2", "SES-M13-U-M13-SVC-1",
    ]
    meta = page1["pagination"]
    assert meta["limit"] == 2 and meta["offset"] == 0
    assert meta["sessions"] == {"count": 2, "total": 3, "limit": 2, "offset": 0, "has_more": True}
    for section in ("trajectory", "approvals", "receipts", "verifications"):
        assert meta[section]["limit"] == (4 if section == "trajectory" else 2)
        assert meta[section]["offset"] == 0
        assert "total" in meta[section] and "has_more" in meta[section]

    page2 = svc.snapshot(limit=2, include_reconcile=False, user_id=user_id, offset=2)
    assert svc.connects == 2
    assert [s["session_id"] for s in page2["sessions"]] == ["SES-M13-U-M13-SVC-0"]
    assert page2["pagination"]["sessions"]["has_more"] is False
    assert page2["pagination"]["sessions"]["total"] == 3


def test_workbench_routes_expose_pagination_and_scope(topology, m4_env):
    control_db = m4_env["control_db"]
    _seed_sessions(control_db, "U-2001", 3)
    _seed_sessions(control_db, "U-2002", 1)
    client = TestClient(create_app(database=topology["intel"]["test_name"], control_database=control_db))

    first = client.get("/api/v1/workbench/sessions?limit=2&offset=0", headers=H_2001)
    assert first.status_code == 200
    body = first.json()
    assert body["count"] == 2 and body["total"] == 3
    assert body["limit"] == 2 and body["offset"] == 0 and body["has_more"] is True
    ids_first = [s["session_id"] for s in body["items"]]

    second = client.get("/api/v1/workbench/sessions?limit=2&offset=2", headers=H_2001)
    assert second.status_code == 200
    body2 = second.json()
    assert body2["count"] == 1 and body2["total"] == 3 and body2["has_more"] is False
    assert set(ids_first).isdisjoint(s["session_id"] for s in body2["items"])

    theirs = client.get("/api/v1/workbench/sessions?limit=2&offset=0", headers=H_2002).json()
    assert theirs["total"] == 1 and theirs["count"] == 1
    assert all(s["user_id"] == "U-2002" for s in theirs["items"])

    overview = client.get("/api/v1/workbench/overview?limit=1&offset=0", headers=H_2001)
    assert overview.status_code == 200
    ov = overview.json()
    assert ov["pagination"]["limit"] == 1 and ov["pagination"]["offset"] == 0
    assert ov["pagination"]["sessions"] == {"count": 1, "total": 3, "limit": 1, "offset": 0, "has_more": True}
    for key in ("sessions", "trajectory", "approvals", "receipts", "verifications"):
        assert isinstance(ov[key], list)
    for path in ("approvals", "receipts", "verifications"):
        resp = client.get(f"/api/v1/workbench/{path}?limit=1&offset=0", headers=H_2001)
        assert resp.status_code == 200
        payload = resp.json()
        assert set(("items", "count", "total", "limit", "offset", "has_more", "scope")) <= set(payload)
        assert payload["count"] == len(payload["items"]) and payload["offset"] == 0

    bad = client.get("/api/v1/workbench/sessions?offset=-1", headers=H_2001)
    assert bad.status_code == 400 and bad.json()["error_code"] == "INVALID_ARGUMENT"
    assert client.get("/api/v1/workbench/overview", headers=H_2001).headers.get("X-Trace-Id")