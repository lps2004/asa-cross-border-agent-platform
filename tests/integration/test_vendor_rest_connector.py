# -*- coding: utf-8 -*-
"""Integration: registered vendor connector replaces sandbox in ingestion/write/webhook seams."""
from __future__ import annotations

import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from app.connectors.capabilities import VENDOR_CONNECTOR_CAPABILITIES
from app.connectors.factory import adapter_for_connector
from app.connectors.service import ConnectorService
from app.connectors.write_service import ConnectorWriteService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.service import IngestionService
from app.ingestion.webhook import WebhookService
from services.vendor_gateway.app import create_app
from tests.contract.test_vendor_rest_adapter import KEY, T1, E1, PathClient

SECRET = "vendor-integration-webhook-secret"


def _register_vendor_oms(svc: ConnectorService, connector_id: str = "CON-VOMS-01") -> None:
    svc.register(
        connector_id, T1, E1, "OMS", "外部 OMS（vendor-rest）",
        "http://127.0.0.1:8051", secret_ref="env:ASA_VENDOR_API_KEY",
        capabilities={
            **VENDOR_CONNECTOR_CAPABILITIES["OMS"],
            "webhook_secret_ref": "env:ASA_VENDOR_WEBHOOK_SECRET",
        },
    )
    svc.set_authority(T1, E1, "orders", connector_id)


def test_registered_vendor_oms_routes_ingestion_and_cursor_without_sandbox(m5_db, monkeypatch):
    monkeypatch.setenv("ASA_VENDOR_API_KEY", KEY)
    gateway = PathClient(create_app())
    svc = ConnectorService(m5_db)
    _register_vendor_oms(svc)

    probe = svc.test_configured_connection("CON-VOMS-01", client=gateway)
    assert probe["ok"] is True and probe["kind"] == "OMS"
    assert "secret_ref" not in probe

    ing = IngestionService(m5_db)
    first = ing.pull_configured("CON-VOMS-01", "orders", limit=2, client=gateway)
    assert first.records_received == 2 and first.raw_inserted == 2
    assert first.next_cursor == "VO-1002" and first.has_more is True
    assert first.cursor_committed is True

    second = ing.pull_configured("CON-VOMS-01", "orders", limit=2, client=gateway)
    assert second.previous_cursor == "VO-1002"
    assert second.records_received == 1 and second.raw_inserted == 1
    assert second.next_cursor == "VO-1003" and second.has_more is False
    assert ing.get_cursor("CON-VOMS-01", "orders") == "VO-1003"

    # New authority/state reuse must not insert duplicates; a fresh cursor-less
    # connector sees one unchanged record on replay compared by payload hash.
    svc.register(
        "CON-VOMS-02", T1, E1, "OMS", "外部 OMS 副本",
        "http://127.0.0.1:8051", secret_ref="env:ASA_VENDOR_API_KEY",
        capabilities=VENDOR_CONNECTOR_CAPABILITIES["OMS"],
    )
    replay = IngestionService(m5_db).pull_configured("CON-VOMS-01", "orders", limit=2, client=gateway)
    assert replay.previous_cursor == "VO-1003"
    assert replay.records_received == 0 and replay.has_more is False

    # Missing secret ref fails closed; plaintext ref is rejected at registration-time use.
    svc.register(
        "CON-VOMS-BADSEC", T1, E1, "OMS", "错误凭据引用",
        "http://127.0.0.1:8051", secret_ref="plaintext-key",
        capabilities=VENDOR_CONNECTOR_CAPABILITIES["OMS"],
    )
    try:
        adapter_for_connector(svc.get("CON-VOMS-BADSEC"), client=gateway)
        raise AssertionError("plaintext secret_ref must be rejected")
    except AppError as exc:
        assert exc.code == ErrorCode.INVALID_ARGUMENT


def test_vendor_oms_write_capability_gate_idempotent_refund_and_webhook(m5_db, monkeypatch):
    monkeypatch.setenv("ASA_VENDOR_API_KEY", KEY)
    monkeypatch.setenv("ASA_VENDOR_WEBHOOK_SECRET", SECRET)
    gateway = PathClient(create_app())
    svc = ConnectorService(m5_db)
    _register_vendor_oms(svc, "CON-VOMS-WRITE-01")

    writer = ConnectorWriteService(m5_db)
    payload = {"change_id": "CHG-INT-001", "order_id": "VO-1001", "amount_cents": 500, "reason": "demo refund"}
    first = writer.execute("CON-VOMS-WRITE-01", "refund", payload, client=gateway)
    second = writer.execute("CON-VOMS-WRITE-01", "refund", payload, client=gateway)
    assert first["state"] == "SUCCEEDED" and second["state"] == "SUCCEEDED"
    assert first["receipt"]["refund_id"] == second["receipt"]["refund_id"]
    assert second["connector_id"] == "CON-VOMS-WRITE-01"

    receipt = writer.query_receipt("CON-VOMS-WRITE-01", "CHG-INT-001", client=gateway)
    assert receipt["state"] == "SUCCEEDED"
    assert receipt["receipt"]["refund_id"] == first["receipt"]["refund_id"]

    # A WMS connector without write_actions/receipt_query is rejected by the capability gate.
    svc.register(
        "CON-VWMS-01", T1, E1, "WMS", "外部 WMS",
        "http://127.0.0.1:8051", secret_ref="env:ASA_VENDOR_API_KEY",
        capabilities=VENDOR_CONNECTOR_CAPABILITIES["WMS"],
    )
    for call in (
        lambda: writer.execute("CON-VWMS-01", "refund", payload, client=gateway),
        lambda: writer.query_receipt("CON-VWMS-01", "CHG-INT-001", client=gateway),
    ):
        try:
            call()
            raise AssertionError("WMS must not pass write/receipt capability gate")
        except AppError as exc:
            assert exc.code == ErrorCode.CONNECTOR_UNSUPPORTED

    # Webhook ingestion accepts the vendor adapter's HMAC verification through the existing gate.
    adapter = adapter_for_connector(svc.get("CON-VOMS-WRITE-01"), client=gateway)
    body = json.dumps({
        "entity_type": "order", "external_id": "VO-1001",
        "payload": {"order_id": "VO-1001", "status": "REFUNDED"},
        "source_updated_at": "2026-12-28T05:00:00Z", "as_of": "2026-12-28T05:00:00Z",
    }, ensure_ascii=False).encode("utf-8")
    ts = str(int(time.time()))
    sig = hmac.new(SECRET.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    accepted = WebhookService(m5_db).receive(
        "CON-VOMS-WRITE-01", adapter,
        {"X-ASA-Timestamp": ts, "X-ASA-Signature": sig, "X-ASA-Event-Id": "EV-V-WH-1"},
        body,
    )
    assert accepted["status"] == "ACCEPTED" and accepted["raw_inserted"] is True