# -*- coding: utf-8 -*-
"""Contract tests for the real-protocol vendor_rest adapter (no sandbox localhost restriction)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlparse, urlunparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app.connectors.capabilities import VENDOR_CONNECTOR_CAPABILITIES
from app.connectors.factory import adapter_for_connector, resolve_secret_ref
from app.connectors.http_adapter import HttpConnectorAdapter
from app.connectors.vendors import VendorRestAdapter
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json
from services.vendor_gateway.app import create_app

KEY = "vendor-test-api-key"
T1, E1 = "TNT-000001", "ENV-000001"


class PathClient:
    """Route absolute URLs to the gateway ASGI app while keeping adapter HTTP semantics."""

    def __init__(self, app):
        self._client = TestClient(app)

    def request(self, method: str, url: str, **kwargs):
        parsed = urlparse(url)
        path = urlunparse(("", "", parsed.path, "", parsed.query, ""))
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("X-Forwarded-Host", parsed.hostname or "")
        return self._client.request(method, path, headers=headers, **kwargs)


@pytest.fixture()
def gateway():
    return PathClient(create_app())


@pytest.fixture(autouse=True)
def _vendor_env(monkeypatch):
    monkeypatch.setenv("ASA_VENDOR_API_KEY", KEY)
    monkeypatch.delenv("ASA_ENV", raising=False)


@pytest.fixture()
def oms(gateway):
    return VendorRestAdapter(
        "OMS", "http://127.0.0.1:8051", KEY, webhook_secret="vendor-wh-secret",
        client=gateway, sleep=lambda _: None,
    )


def test_vendor_oms_connection_cursor_pagination_and_order_mapping(oms):
    probe = oms.test_connection(T1, E1)
    assert probe["ok"] is True and probe["kind"] == "OMS"
    assert probe["vendor"] == "vendor-reference-gateway"

    page1 = oms.pull_incremental(T1, E1, "orders", limit=2)
    assert page1.domain == "orders"
    assert page1.has_more is True and page1.next_cursor == "VO-1002"
    assert [r.external_id for r in page1.records] == ["VO-1001", "VO-1002"]
    first = page1.records[0]
    assert first.entity_type == "order"
    assert first.payload["total_cents"] == 12850
    assert first.payload["currency"] == "USD"
    assert first.payload["customer_id"] == "CUS-001"
    assert first.payload["line_items"] == [
        {"line_id": "LI-1", "sku": "SKU-1001", "qty": 2, "unit_price_cents": 3900},
        {"line_id": "LI-2", "sku": "SKU-1002", "qty": 1, "unit_price_cents": 5050},
    ]
    assert first.source_updated_at == "2026-12-28T02:00:00Z"

    page2 = oms.pull_incremental(T1, E1, "orders", cursor=page1.next_cursor, limit=2)
    assert [r.external_id for r in page2.records] == ["VO-1003"]
    assert page2.has_more is False
    assert page2.records[0].payload["total_cents"] == 1500

    filtered = oms.read_domain(T1, E1, "orders", {"order_id": "VO-1002"})
    assert [r.external_id for r in filtered] == ["VO-1002"]


def test_vendor_wms_read_and_capability_gates(gateway):
    wms = VendorRestAdapter("WMS", "http://127.0.0.1:8051", KEY, client=gateway, sleep=lambda _: None)
    page = wms.pull_incremental(T1, E1, "inventory", limit=10)
    assert len(page.records) == 3 and page.has_more is False
    assert page.records[0].entity_type == "inventory"
    assert page.records[0].payload["sku"] == "SKU-1001"
    assert page.records[0].payload["available_qty"] == 32
    assert page.records[0].payload["reserved_qty"] == 8
    assert page.records[0].payload["frozen_qty"] == 0
    assert page.records[0].payload["unusable_qty"] == 0
    assert page.records[0].payload["in_transit_qty"] == 4
    warehouses = wms.read_domain(T1, E1, "warehouses")
    assert [r.external_id for r in warehouses] == ["WH-US-01", "WH-EU-01"]
    batches = wms.read_domain(T1, E1, "inbound_batches")
    assert [r.external_id for r in batches] == ["VB-1001-ETA"]
    assert batches[0].entity_type == "inbound_batch"
    assert batches[0].payload["qty"] == 4 and batches[0].payload["eta_date"] == "2027-01-05"
    receipts = wms.read_domain(T1, E1, "receipts")
    assert [r.external_id for r in receipts] == ["VR-1001"]
    assert receipts[0].entity_type == "receipt"
    assert receipts[0].payload["expected_qty"] == 10 and receipts[0].payload["qualified_qty"] == 10

    with pytest.raises(AppError) as exc:
        wms.write_action(T1, E1, "refund", {"idempotency_key": "CHG-1", "order_id": "VO-1001"})
    assert exc.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    with pytest.raises(AppError) as exc:
        wms.query_receipt(T1, E1, "CHG-1")
    assert exc.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    with pytest.raises(AppError) as exc:
        wms.pull_incremental(T1, E1, "orders")
    assert exc.value.code == ErrorCode.CONNECTOR_UNSUPPORTED


def test_vendor_auth_retry_429_and_error_mapping():
    calls: list[tuple[str, str]] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("orders") and len([c for c in calls if c[1].endswith("orders")]) == 1:
            return httpx.Response(429, headers={"Retry-After": "0.5"}, json={"error_code": "RATE_LIMITED"})
        if request.url.path.endswith("orders") and len([c for c in calls if c[1].endswith("orders")]) == 2:
            return httpx.Response(503, json={"error_code": "UPSTREAM_UNAVAILABLE"})
        if request.url.path.endswith("test-connection"):
            return httpx.Response(401, json={"error_code": "UNAUTHORIZED"})
        if request.url.path.endswith("inventory"):
            return httpx.Response(200, json={"data": [{"id": "BAD"}], "page": {"has_more": False}})
        return httpx.Response(200, json={"data": [], "page": {"next_cursor": None, "has_more": False}})

    client = httpx.Client(base_url="https://vendor.example.test", transport=httpx.MockTransport(handler))
    adapter = VendorRestAdapter("OMS", "https://vendor.example.test", KEY, client=client, sleep=sleeps.append)
    with pytest.raises(AppError) as exc:
        adapter.test_connection(T1, E1)
    assert exc.value.code == ErrorCode.UNAUTHORIZED

    page = adapter.pull_incremental(T1, E1, "orders", limit=2)
    assert page.records == () and page.has_more is False
    assert len(calls) == 4  # 1 auth + 2 retryable orders + 1 success
    assert sleeps == [0.5, 0.4]

    malformed_client = httpx.Client(
        base_url="https://vendor.example.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(
            200, json={"data": [{"id": "BAD"}], "page": {"has_more": False}},
        )),
    )
    malformed = VendorRestAdapter("WMS", "https://vendor.example.test", KEY, client=malformed_client, sleep=lambda _: None)
    with pytest.raises(AppError) as exc:
        malformed.pull_incremental(T1, E1, "inventory")
    assert exc.value.code == ErrorCode.CONNECTOR_UNAVAILABLE


def test_vendor_refund_idempotency_receipt_and_conflict(oms):
    payload = {
        "idempotency_key": "CHG-VENDOR-1", "order_id": "VO-1001",
        "amount_cents": 12850, "reason": "damaged item",
    }
    first = oms.write_action(T1, E1, "refund", payload)
    assert first["state"] == "SUCCEEDED"
    assert first["receipt"]["refund_id"].startswith("RF-")
    assert first["receipt"]["amount_cents"] == 12850

    replay = oms.write_action(T1, E1, "refund", payload)
    assert replay["operation_id"] == first["operation_id"]
    assert replay["receipt"]["refund_id"] == first["receipt"]["refund_id"]
    assert replay["idempotency_key"] == "CHG-VENDOR-1"

    queried = oms.query_receipt(T1, E1, "CHG-VENDOR-1")
    assert queried["state"] == "SUCCEEDED" and queried["receipt"]["refund_id"] == first["receipt"]["refund_id"]

    with pytest.raises(AppError) as exc:
        oms.write_action(T1, E1, "refund", {**payload, "amount_cents": 100})
    assert exc.value.code == ErrorCode.IDEMPOTENCY_CONFLICT

    with pytest.raises(AppError) as exc:
        oms.write_action(T1, E1, "refund", {"order_id": "VO-1001", "amount_cents": 100})
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    with pytest.raises(AppError) as exc:
        oms.write_action(T1, E1, "refund", {**payload, "idempotency_key": "CHG-VENDOR-2", "order_id": "VO-9999"})
    assert exc.value.code == ErrorCode.NOT_FOUND

    missing = oms.query_receipt(T1, E1, "CHG-NOT-EXIST")
    assert missing["state"] == "NOT_FOUND" and missing["receipt"] is None

    # Wrong tenant scope is denied by the vendor account (403 -> FORBIDDEN).
    wrong_scope = VendorRestAdapter("OMS", "http://127.0.0.1:8051", KEY, client=oms._client, sleep=lambda _: None)
    with pytest.raises(AppError) as exc:
        wrong_scope.test_connection("TNT-000002", "ENV-000003")
    assert exc.value.code == ErrorCode.FORBIDDEN


def test_vendor_webhook_hmac_and_timestamp_window(oms, gateway):
    body = json.dumps({
        "entity_type": "order", "external_id": "VO-1001", "payload": {"status": "REFUNDED"},
        "source_updated_at": "2026-12-28T05:00:00Z", "as_of": "2026-12-28T05:00:00Z",
    }).encode("utf-8")
    ts = str(int(time.time()))
    sig = hmac.new(b"vendor-wh-secret", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    headers = {"X-Vendor-Timestamp": ts, "X-Vendor-Signature": sig, "X-Vendor-Event-Id": "EV-V-1"}
    ok = oms.webhook_verify(T1, E1, headers, body)
    assert ok["ok"] is True and ok["event_id"] == "EV-V-1" and ok["timestamp"] == int(ts)

    bad = oms.webhook_verify(T1, E1, headers, body + b" ")
    assert bad == {"ok": False, "reason": "signature_invalid"}

    old_ts = str(int(time.time()) - 1000)
    old_sig = hmac.new(b"vendor-wh-secret", f"{old_ts}.".encode() + body, hashlib.sha256).hexdigest()
    stale = oms.webhook_verify(T1, E1, {
        "X-Vendor-Timestamp": old_ts, "X-Vendor-Signature": old_sig, "X-Vendor-Event-Id": "EV-V-2",
    }, body)
    assert stale["ok"] is False and stale["reason"] == "timestamp_invalid"

    no_secret = VendorRestAdapter("OMS", "http://127.0.0.1:8051", KEY, client=gateway, sleep=lambda _: None)
    assert no_secret.webhook_verify(T1, E1, headers, body)["reason"] == "secret_not_configured"


def test_factory_secret_refs_https_policy_and_default_sandbox(monkeypatch):
    connector = {
        "kind": "OMS", "base_url": "https://vendor.example.test",
        "secret_ref": "env:ASA_VENDOR_API_KEY",
        "capabilities_json": {**VENDOR_CONNECTOR_CAPABILITIES["OMS"], "webhook_secret_ref": "env:ASA_VENDOR_WEBHOOK_SECRET"},
    }
    monkeypatch.setenv("ASA_VENDOR_API_KEY", KEY)
    monkeypatch.setenv("ASA_VENDOR_WEBHOOK_SECRET", "vendor-wh-secret")
    adapter = adapter_for_connector(connector)
    assert isinstance(adapter, VendorRestAdapter)
    assert adapter.kind == "OMS"

    with pytest.raises(AppError) as exc:
        resolve_secret_ref("plaintext-secret")
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError) as exc:
        resolve_secret_ref("env:ASA_MISSING_SECRET")
    assert exc.value.code == ErrorCode.CONNECTOR_UNAVAILABLE

    monkeypatch.setenv("ASA_ENV", "production")
    with pytest.raises(AppError) as exc:
        VendorRestAdapter("OMS", "http://127.0.0.1:8051", KEY)
    assert exc.value.code == ErrorCode.FORBIDDEN
    monkeypatch.delenv("ASA_ENV")

    sandbox_connector = {
        "kind": "OMS", "base_url": "http://127.0.0.1:8050", "secret_ref": "env:ASA_SANDBOX_TOKEN",
        "capabilities_json": {"kind": "OMS", "implemented": True, "read_domains": ["orders"]},
    }
    assert isinstance(adapter_for_connector(sandbox_connector), HttpConnectorAdapter)