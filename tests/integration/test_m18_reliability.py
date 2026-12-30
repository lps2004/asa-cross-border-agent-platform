# -*- coding: utf-8 -*-
"""M18 integration: HTTP Idempotency-Key middleware, transactional outbox and signed webhook."""
from __future__ import annotations

import json
import threading
import urllib.request
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.infrastructure.db import business_connect
from app.infrastructure.outbox import OutboxDispatcher, enqueue_event, sign_body
from app.infrastructure.util import sha256_hex
from scripts.outbox_receiver import create_server
from tests.conftest import connect_root

IDENTITY = {
    "X-Tenant-Id": "TNT-000001",
    "X-Environment-Id": "ENV-000001",
    "X-User-Id": "U-2001",
}


@pytest.fixture()
def clean_reliability(topology):
    control_db = topology["control"]["test_name"]
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM idempotency_records")
            cur.execute("DELETE FROM outbox_events")
        yield control_db
    finally:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM idempotency_records")
            cur.execute("DELETE FROM outbox_events")
        conn.close()


def _add_outbox_event(control_db: str, *, event_type: str = "execution.succeeded", now=None) -> str:
    conn = business_connect("control", control_db, autocommit=False, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            event_id = enqueue_event(
                cur, tenant_id="TNT-000001", env_id="ENV-000001", event_type=event_type,
                aggregate_type="execution", aggregate_id="CHG-M18-TEST",
                payload={"change_id": "CHG-M18-TEST", "state": "SUCCEEDED"}, now=now,
            )
        conn.commit()
        return event_id
    finally:
        conn.close()


def test_idempotency_key_replays_conflicts_and_in_progress(monkeypatch, topology, clean_reliability):
    monkeypatch.setenv("ASA_AUTH_MODE", "dev")
    control_db = clean_reliability
    app = create_app(
        database=topology["intel"]["test_name"], control_database=control_db,
    )
    client = TestClient(app)
    path = "/api/v1/alerts/ALRT-M18-MISSING/claim"
    key = "m18-idem-key-1"
    headers = {**IDENTITY, "Idempotency-Key": key, "Content-Type": "application/json"}

    first = client.post(path, headers=headers, content='{"note":"a"}')
    assert first.status_code == 404
    assert "Idempotency-Replayed" not in first.headers
    second = client.post(path, headers=headers, content='{"note":"a"}')
    assert second.status_code == 404
    assert second.headers.get("Idempotency-Replayed") == "true"
    assert second.json() == first.json()

    conflict = client.post(path, headers=headers, content='{"note":"b"}')
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

    # Simulate another request with the same scope/key still PROCESSING.
    in_progress_key = "m18-idem-in-progress"
    body = "{}"
    scope_key = sha256_hex(
        f"TNT-000001|ENV-000001|U-2001|POST|{path}|{in_progress_key}"
    )
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO idempotency_records (scope_key, tenant_id, env_id, principal_id, method, path, "
                " idempotency_key, request_hash, status, created_at, updated_at, expires_at) "
                "VALUES (%s,'TNT-000001','ENV-000001','U-2001','POST',%s,%s,%s,'PROCESSING',"
                " UTC_TIMESTAMP(3), UTC_TIMESTAMP(3), DATE_ADD(UTC_TIMESTAMP(3), INTERVAL 1 DAY))",
                (scope_key, path, in_progress_key, sha256_hex(body)),
            )
    finally:
        conn.close()
    busy = client.post(
        path, headers={**IDENTITY, "Idempotency-Key": in_progress_key, "Content-Type": "application/json"},
        content=body,
    )
    assert busy.status_code == 409
    assert busy.json()["error_code"] == "IDEMPOTENCY_IN_PROGRESS"


def test_outbox_dispatch_signed_webhook_receiver_and_duplicate(clean_reliability):
    control_db = clean_reliability
    event_id = _add_outbox_event(control_db)
    server = create_server("127.0.0.1", 0, "m18-webhook-secret")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}/webhook"
    captured: list[tuple[str, bytes, dict[str, str]]] = []

    def sender(target_url, raw_body, headers):
        captured.append((target_url, raw_body, headers))
        req = urllib.request.Request(target_url, data=raw_body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=3) as response:  # noqa: S310 - local test server
            return int(response.status)

    try:
        dispatcher = OutboxDispatcher(
            control_db, webhook_url=url, secret="m18-webhook-secret", sender=sender,
        )
        summary = dispatcher.dispatch_once()
        assert summary["configured"] is True and summary["claimed"] == 1 and summary["sent"] == 1
        assert len(captured) == 1
        _, raw_body, headers = captured[0]
        assert headers["X-ASA-Event-Id"] == event_id
        assert headers["X-ASA-Signature"] == sign_body(raw_body, "m18-webhook-secret")
        payload = json.loads(raw_body.decode("utf-8"))
        assert payload["event_type"] == "execution.succeeded"
        assert payload["tenant_id"] == "TNT-000001" and payload["env_id"] == "ENV-000001"
        assert payload["data"]["change_id"] == "CHG-M18-TEST"
        assert len(server.inbox.events) == 1
        # Receiver deduplicates by event_id on redelivery.
        req = urllib.request.Request(url, data=raw_body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=3) as response:  # noqa: S310
            duplicate = json.loads(response.read().decode("utf-8"))
        assert duplicate["duplicate"] is True
        assert len(server.inbox.events) == 1

        row = business_connect("control", control_db, autocommit=True, dict_cursor=True)
        try:
            with row.cursor() as cur:
                cur.execute("SELECT status, attempts, sent_at FROM outbox_events WHERE event_id=%s", (event_id,))
                saved = cur.fetchone()
        finally:
            row.close()
        assert saved["status"] == "SENT" and int(saved["attempts"]) == 1 and saved["sent_at"] is not None
        assert dispatcher.dispatch_once()["claimed"] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_outbox_retry_backoff_then_dead_letter(clean_reliability):
    control_db = clean_reliability
    clock = datetime(2026, 12, 30, 10, 0, 0)
    event_id = _add_outbox_event(control_db, event_type="gate.decided", now=clock)
    calls: list[int] = []

    def failing_sender(url, body, headers):
        calls.append(1)
        raise RuntimeError("receiver down")

    dispatcher = OutboxDispatcher(
        control_db, webhook_url="http://127.0.0.1:9/unreachable", sender=failing_sender,
        max_attempts=2, backoff_base_s=30, now_fn=lambda: clock,
    )
    first = dispatcher.dispatch_once()
    assert first["claimed"] == 1 and first["retried"] == 1 and first["dead_letter"] == 0
    assert len(calls) == 1
    conn = business_connect("control", control_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, attempts, next_attempt_at FROM outbox_events WHERE event_id=%s", (event_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    assert row["status"] == "PENDING" and int(row["attempts"]) == 1
    assert row["next_attempt_at"] == clock + timedelta(seconds=30)
    assert dispatcher.dispatch_once()["claimed"] == 0  # backoff not elapsed
    clock = clock + timedelta(seconds=30)
    second = dispatcher.dispatch_once()
    assert second["claimed"] == 1 and second["dead_letter"] == 1
    assert len(calls) == 2
    conn = business_connect("control", control_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, attempts, last_error FROM outbox_events WHERE event_id=%s", (event_id,))
            final = cur.fetchone()
    finally:
        conn.close()
    assert final["status"] == "DEAD_LETTER" and int(final["attempts"]) == 2
    assert "RuntimeError" in final["last_error"]


def test_gate_decision_writes_outbox_in_same_transaction(m4_env):
    from app.agents.execution import ExecutionControl
    from app.decisions.service import ChangeService
    from services.supply.service import SupplyService
    from services.trade.service import TradeService

    control_db = m4_env["control_db"]
    supply = SupplyService(database=m4_env["supply_db"])
    trade = TradeService(database=m4_env["trade_db"])
    changes = ChangeService(control_db, supply=supply, trade=trade)
    control = ExecutionControl(database=control_db)
    as_of = "2026-12-28T12:00:00+08:00"
    now = datetime(2026, 12, 28, 12, 0)
    run_id = control.create_run("SES-M18-OUTBOX", "U-2001")
    all_plan = supply.plan_replenishment("WH-US-01", as_of=as_of)
    skus = [s["sku_id"] for s in all_plan["suggestions"]][:2]
    plan = supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=as_of)
    stage = changes.stage_replenishment(
        "SES-M18-OUTBOX", run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], now=now,
    )
    approved = changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=stage["consumer_generation"], now=now,
    )
    assert approved["gate_status"] == "APPROVED"
    conn = business_connect("control", control_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT event_type, aggregate_id, tenant_id, env_id, status, payload_json "
                "FROM outbox_events WHERE event_type='gate.decided' AND aggregate_id=%s",
                (stage["gate_id"],),
            )
            rows = list(cur.fetchall())
    finally:
        conn.close()
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "PENDING" and row["tenant_id"] == "TNT-000001" and row["env_id"] == "ENV-000001"
    payload = json.loads(row["payload_json"]) if isinstance(row["payload_json"], str) else row["payload_json"]
    assert payload["gate_id"] == stage["gate_id"] and payload["decision"] == "approve"
