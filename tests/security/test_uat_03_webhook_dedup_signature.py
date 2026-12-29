# -*- coding: utf-8 -*-
"""UAT-03: webhook HMAC signature, +/-300s window, dedup/replay, conflict isolation."""
from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.connectors.registry import ConnectorRegistry
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.webhook import WebhookService
from services.sandbox.app import create_app
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"
SECRET = "m5-webhook-test-secret"


@pytest.fixture()
def registry():
    return ConnectorRegistry.build_default(base_url="", client=TestClient(create_app()))


def _headers(body: bytes, event_id: str = "EVT-9001", *, secret: str = SECRET, ts: int | None = None,
             bad_sig: bool = False) -> dict[str, str]:
    stamp = str(int(time.time()) if ts is None else ts)
    sig = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    if bad_sig:
        sig = "00" * 32
    return {"X-ASA-Timestamp": stamp, "X-ASA-Signature": sig, "X-ASA-Event-Id": event_id}


def _body(external_id: str = "ORD-WH-9001", paid: int = 1200) -> bytes:
    return json.dumps({
        "entity_type": "order",
        "external_id": external_id,
        "payload": {"order_no": external_id, "status": "PAID", "paid_cents": paid, "currency": "USD"},
        "source_updated_at": "2026-12-28T10:00:00+08:00",
        "as_of": "2026-12-28T12:00:00+08:00",
    }, ensure_ascii=False).encode("utf-8")


def _setup_oms(m5_db, connector_id="CON-OMS-01", tenant=T1, env=E1, authority=True):
    svc = ConnectorService(m5_db)
    svc.register(connector_id, tenant, env, "OMS", "OMS 沙箱", "http://127.0.0.1:8050")
    if authority:
        svc.set_authority(tenant, env, "orders", connector_id)
    return WebhookService(m5_db)


def test_valid_webhook_accepted_then_duplicate_and_conflict_isolated(m5_db, monkeypatch, registry):
    monkeypatch.setenv("ASA_SANDBOX_WEBHOOK_SECRET", SECRET)
    wh = _setup_oms(m5_db)
    body = _body()
    accepted = wh.receive("CON-OMS-01", registry.get("OMS"), _headers(body), body, trace_id="trace-wh-1")
    assert accepted["status"] == "ACCEPTED" and accepted["raw_inserted"] is True
    assert accepted["event_id"] and accepted["raw_id"]

    replay = wh.receive("CON-OMS-01", registry.get("OMS"), _headers(body), body)
    assert replay["status"] == "DUPLICATE" and replay["duplicate"] is True
    assert replay["event_id"] == accepted["event_id"] and replay["raw_inserted"] is False

    conflict_body = _body("ORD-WH-9002", paid=9999)
    conflict = wh.receive("CON-OMS-01", registry.get("OMS"), _headers(conflict_body), conflict_body)
    assert conflict["status"] == "CONFLICT"
    assert conflict["quality_status"] == "ISOLATED" and conflict["quality_issue_id"]
    assert conflict["raw_id"] is None

    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT payload_hash, status FROM webhook_events WHERE connector_id='CON-OMS-01' ORDER BY status")
            events = cur.fetchall()
            cur.execute("SELECT external_id, version FROM raw_records WHERE connector_id='CON-OMS-01'")
            raws = cur.fetchall()
            cur.execute(
                "SELECT entity_type, issue_type, severity, status FROM quality_issues WHERE tenant_id=%s AND env_id=%s",
                (T1, E1),
            )
            issues = cur.fetchall()
    finally:
        root.close()
    assert sorted(e[1] for e in events) == ["ACCEPTED", "CONFLICT"]
    assert raws == (("ORD-WH-9001", 1),)
    assert issues == (("order", "CONFLICT", "HIGH", "ISOLATED"),)


def test_bad_signature_missing_headers_and_timestamp_window(m5_db, monkeypatch, registry):
    monkeypatch.setenv("ASA_SANDBOX_WEBHOOK_SECRET", SECRET)
    wh = _setup_oms(m5_db)
    body = _body()
    with pytest.raises(AppError) as sig:
        wh.receive("CON-OMS-01", registry.get("OMS"), _headers(body, bad_sig=True), body)
    assert sig.value.code == ErrorCode.WEBHOOK_SIGNATURE_INVALID
    with pytest.raises(AppError) as missing:
        wh.receive("CON-OMS-01", registry.get("OMS"), {"X-ASA-Event-Id": "EVT-1"}, body)
    assert missing.value.code == ErrorCode.WEBHOOK_SIGNATURE_INVALID
    for ts in (int(time.time()) - 301, int(time.time()) + 301):
        with pytest.raises(AppError) as stale:
            wh.receive("CON-OMS-01", registry.get("OMS"), _headers(body, ts=ts), body)
        assert stale.value.code == ErrorCode.WEBHOOK_TIMESTAMP_INVALID
    # wrong secret signature fails
    with pytest.raises(AppError) as wrong_secret:
        wh.receive("CON-OMS-01", registry.get("OMS"), _headers(body, secret="other-secret"), body)
    assert wrong_secret.value.code == ErrorCode.WEBHOOK_SIGNATURE_INVALID


def test_capability_authority_and_tenant_isolation(m5_db, monkeypatch, registry):
    monkeypatch.setenv("ASA_SANDBOX_WEBHOOK_SECRET", SECRET)
    wh = _setup_oms(m5_db, "CON-OMS-NOAUTH", authority=False)
    body = _body()
    with pytest.raises(AppError) as no_auth:
        wh.receive("CON-OMS-NOAUTH", registry.get("OMS"), _headers(body), body)
    assert no_auth.value.code == ErrorCode.AUTHORITY_REQUIRED
    with pytest.raises(AppError) as missing:
        wh.receive("CON-OMS-404", registry.get("OMS"), _headers(body), body)
    assert missing.value.code == ErrorCode.CONNECTOR_NOT_FOUND
    assert "TNT-000002" not in str(missing.value)

    svc = ConnectorService(m5_db)
    svc.register("CON-ERP-01", T1, E1, "ERP", "ERP", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "catalog", "CON-ERP-01")
    with pytest.raises(AppError) as no_webhook:
        wh.receive("CON-ERP-01", registry.get("ERP"), _headers(body), body)
    assert no_webhook.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    svc.register("CON-OMS-DIS", T1, E1, "OMS", "停用", "http://127.0.0.1:8050", status="DISABLED")
    with pytest.raises(AppError) as disabled:
        wh.receive("CON-OMS-DIS", registry.get("OMS"), _headers(body), body)
    assert disabled.value.code == ErrorCode.CONNECTOR_DISABLED

    t1 = _setup_oms(m5_db, "CON-OMS-T1", T1, E1)
    t2 = _setup_oms(m5_db, "CON-OMS-T2", T2, E3)
    t1_res = t1.receive("CON-OMS-T1", registry.get("OMS"), _headers(body, "EVT-SHARED"), body)
    t2_res = t2.receive("CON-OMS-T2", registry.get("OMS"), _headers(body, "EVT-SHARED"), body)
    assert t1_res["status"] == "ACCEPTED" and t2_res["status"] == "ACCEPTED"
    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT connector_id, tenant_id FROM webhook_events WHERE external_event_id='EVT-SHARED' ORDER BY connector_id")
            rows = cur.fetchall()
            cur.execute("SELECT connector_id, tenant_id FROM raw_records WHERE connector_id IN ('CON-OMS-T1','CON-OMS-T2') ORDER BY connector_id")
            raws = cur.fetchall()
    finally:
        root.close()
    assert rows == (("CON-OMS-T1", T1), ("CON-OMS-T2", T2))
    assert raws == (("CON-OMS-T1", T1), ("CON-OMS-T2", T2))