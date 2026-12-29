# -*- coding: utf-8 -*-
"""UAT-25: sandbox production boundary, disable switches, deterministic fault scenarios."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.connectors.http_adapter import HttpConnectorAdapter
from app.connectors.registry import ConnectorRegistry
from app.domain.errors import AppError, ErrorCode
from services.sandbox.app import create_app
from services.sandbox.fixtures import SCENARIOS, domain_records

T1, E1 = "TNT-000001", "ENV-000001"
Q = {"tenant_id": T1, "env_id": E1}


@pytest.fixture()
def client():
    return TestClient(create_app())


def test_both_disable_switches_block_every_business_endpoint(monkeypatch, client):
    paths = [
        ("GET", "/v1/erp/capabilities", None),
        ("GET", "/v1/erp/test-connection", Q),
        ("GET", "/v1/erp/domains/catalog/records", Q),
        ("GET", "/v1/erp/domains/catalog/read", Q),
        ("POST", "/v1/erp/write-action", Q),
        ("POST", "/v1/erp/receipts/query", Q),
        ("POST", "/v1/oms/webhook/verify", Q),
    ]
    for env_name in ("SANDBOX_ENABLED", "ASA_SANDBOX_ENABLED"):
        monkeypatch.delenv("SANDBOX_ENABLED", raising=False)
        monkeypatch.delenv("ASA_SANDBOX_ENABLED", raising=False)
        monkeypatch.setenv(env_name, "0")
        for method, path, params in paths:
            resp = client.request(method, path, params=params)
            assert resp.status_code == 503, (env_name, path, resp.text)
            assert resp.json()["error_code"] == "SANDBOX_DISABLED"
        health = client.get("/health").json()
        assert health["enabled"] is False


def test_production_environment_refuses_sandbox(monkeypatch, client):
    monkeypatch.setenv("ASA_ENV", "production")
    assert client.get("/health").json()["enabled"] is False
    for method, path in (
        ("GET", "/v1/erp/capabilities"),
        ("GET", "/v1/wms/domains/inventory/read"),
        ("POST", "/v1/oms/webhook/verify"),
    ):
        resp = client.request(method, path, params=Q)
        assert resp.status_code == 503
        assert resp.json()["error_code"] == "SANDBOX_DISABLED"

    with pytest.raises(AppError) as exc:
        HttpConnectorAdapter("ERP")
    assert exc.value.code == ErrorCode.FORBIDDEN
    with pytest.raises(AppError) as reg_exc:
        ConnectorRegistry.build_default()
    assert reg_exc.value.code == ErrorCode.FORBIDDEN


@pytest.mark.parametrize(
    "url",
    ["http://example.com:8050", "https://api.vendor.test", "http://10.0.0.5:8050", "ftp://127.0.0.1:8050"],
)
def test_non_localhost_sandbox_url_is_rejected(monkeypatch, url):
    monkeypatch.delenv("ASA_ENV", raising=False)
    with pytest.raises(AppError) as exc:
        HttpConnectorAdapter("ERP", base_url=url)
    assert exc.value.code == ErrorCode.FORBIDDEN


def test_localhost_and_env_override_are_allowed(monkeypatch):
    monkeypatch.delenv("ASA_ENV", raising=False)
    monkeypatch.setenv("ASA_SANDBOX_BASE_URL", "http://127.0.0.1:18050")
    adapter = HttpConnectorAdapter("ERP")
    assert adapter.base_url == "http://127.0.0.1:18050"
    assert HttpConnectorAdapter("ERP", base_url="http://localhost:8050").base_url == "http://localhost:8050"
    assert HttpConnectorAdapter("ERP", base_url="http://[::1]:8050").base_url == "http://[::1]:8050"
    with pytest.raises(AppError) as exc:
        HttpConnectorAdapter("ERP", base_url="")
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT


def test_fixed_fault_scenarios_are_reproducible(monkeypatch):
    monkeypatch.delenv("ASA_ENV", raising=False)
    client = TestClient(create_app())
    baseline_inv = client.get(
        "/v1/wms/domains/inventory/read", params=Q, headers={"X-ASA-Sandbox-Scenario": "BASELINE"}
    ).json()["records"]
    stale_inv = client.get(
        "/v1/wms/domains/inventory/read", params=Q, headers={"X-ASA-Sandbox-Scenario": "STALE_WMS"}
    ).json()["records"]
    assert stale_inv[0]["source_updated_at"] == "2026-12-20T10:00:00+08:00"
    assert baseline_inv[0]["source_updated_at"] != stale_inv[0]["source_updated_at"]

    baseline_fin = client.get("/v1/finance/domains/finance/read", params=Q).json()["records"]
    missing_fin = client.get(
        "/v1/finance/domains/finance/read", params=Q, headers={"X-ASA-Sandbox-Scenario": "MISSING_FEE"}
    ).json()["records"]
    assert len(baseline_fin) == 4 and len(missing_fin) == 2

    revoked = client.get(
        "/v1/erp/test-connection", params=Q, headers={"X-ASA-Sandbox-Scenario": "PERMISSION_REVOKED"}
    )
    assert revoked.status_code == 403 and revoked.json()["error_code"] == "PERMISSION_REVOKED"

    dup = client.get(
        "/v1/oms/domains/orders/read", params=Q, headers={"X-ASA-Sandbox-Scenario": "DUPLICATE_EVENT"}
    ).json()["records"]
    baseline_orders = client.get("/v1/oms/domains/orders/read", params=Q).json()["records"]
    assert len(dup) == len(baseline_orders) + 1
    assert dup[-1]["external_id"] == dup[0]["external_id"]
    assert dup[-1]["payload"] == dup[0]["payload"]

    for scenario in SCENARIOS:
        assert domain_records("catalog", scenario) == domain_records("catalog", scenario)


def test_env_scenario_invalid_header_and_no_write_endpoint_side_effects(monkeypatch, client):
    monkeypatch.delenv("ASA_ENV", raising=False)
    monkeypatch.setenv("SANDBOX_SCENARIO", "STALE_WMS")
    resp = client.get("/v1/wms/domains/inventory/read", params=Q)
    assert resp.status_code == 200
    assert resp.json()["scenario"] == "STALE_WMS"
    assert resp.json()["records"][0]["source_updated_at"] == "2026-12-20T10:00:00+08:00"

    bad = client.get("/v1/wms/domains/inventory/read", params=Q, headers={"X-ASA-Sandbox-Scenario": "DROP_TABLE"})
    assert bad.status_code == 400 and bad.json()["error_code"] == "INVALID_ARGUMENT"
    assert client.post("/v1/erp/write-action", params=Q, json={"payload": {"x": 1}}).status_code == 501