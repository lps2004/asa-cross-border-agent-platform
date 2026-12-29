# -*- coding: utf-8 -*-
"""M7-T5 e2e: SSE replay, Last-Event-ID resume, live follow and authorization."""
from __future__ import annotations

import json
import threading
import time

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.execution.event_log import EventLog

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_2002 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2002"}


def _parse_frames(text: str) -> list[dict]:
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        data_lines = [line[5:].strip() for line in block.splitlines() if line.startswith("data:")]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


def _wait_done(client: TestClient, analysis_id: str, timeout: float = 45.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/api/v1/analyses/{analysis_id}", headers=H_2001)
        if r.status_code == 200 and r.json()["status"] in {"COMPLETED", "DEGRADED", "BLOCKED", "FAILED"}:
            return r.json()
        time.sleep(0.15)
    raise AssertionError("analysis did not finish")


def test_sse_events_replay_resume_and_authorization(topology, m3_db, m4_env):
    control_db = m4_env["control_db"]
    # clean the append-only events table for a deterministic replay window
    from tests.conftest import connect_root
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            cur.execute("TRUNCATE TABLE events")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()

    app = create_app(database=m3_db, control_database=control_db)
    client = TestClient(app)
    accepted = client.post("/api/v1/analyses", headers=H_2001, json={
        "question": "请给出 WH-US-01 的补货建议", "warehouse_id": "WH-US-01", "scene": "REPLENISHMENT",
    }).json()
    detail = _wait_done(client, accepted["analysis_id"])
    assert detail["status"] == "COMPLETED"

    resp = client.get(f"/api/v1/runs/{accepted['run_id']}/events?wait_s=1", headers=H_2001)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = _parse_frames(resp.text)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    kinds = [e["kind"] for e in events]
    assert kinds[0] == "run.started" and kinds[-1] == "run.completed"
    assert "review_result" in kinds and "agent.completed" in kinds
    assert all(e["run_id"] == accepted["run_id"] for e in events)
    assert "Traceback" not in resp.text

    # Resume strictly after the first event id via Last-Event-ID.
    first_id = str(events[0]["id"])
    resumed = client.get(
        f"/api/v1/runs/{accepted['run_id']}/events?wait_s=1",
        headers={**H_2001, "Last-Event-ID": first_id},
    )
    resumed_events = _parse_frames(resumed.text)
    assert [e["seq"] for e in resumed_events] == list(range(2, len(events) + 1))
    assert [e["id"] for e in resumed_events] == [e["id"] for e in events[1:]]

    assert client.get(f"/api/v1/runs/{accepted['run_id']}/events?wait_s=1", headers=H_2002).status_code == 403
    assert client.get(f"/api/v1/runs/{accepted['run_id']}/events?wait_s=1").status_code == 401
    assert client.get("/api/v1/runs/RUN-NOT-EXIST/events?wait_s=1", headers=H_2001).status_code == 404


def test_event_log_follow_streams_live_append_until_terminal(topology):
    control_db = topology["control"]["test_name"]
    from tests.conftest import connect_root
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            cur.execute("TRUNCATE TABLE events")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()
    log = EventLog(control_database=control_db)
    log.append(run_id="RUN-T5-LIVE", session_id="SES-T5-LIVE", kind="run.started", payload={"a": 1})
    frames: list[str] = []

    def consume():
        frames.extend(log.follow("RUN-T5-LIVE", poll_interval=0.05, timeout_s=3))

    t = threading.Thread(target=consume)
    t.start()
    time.sleep(0.2)
    log.append(run_id="RUN-T5-LIVE", session_id="SES-T5-LIVE", kind="run.completed", payload={"ok": True})
    t.join(timeout=5)
    assert not t.is_alive()
    events = _parse_frames("".join(frames))
    assert [e["kind"] for e in events] == ["run.started", "run.completed"]
    assert [e["seq"] for e in events] == [1, 2]