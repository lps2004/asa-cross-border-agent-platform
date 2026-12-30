# -*- coding: utf-8 -*-
"""M1 connector contract tests (ports + sandbox :8050 app via TestClient)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.connectors.capabilities import CONNECTOR_CAPABILITIES, SEEDED_KINDS
from app.domain.errors import AppError, ErrorCode
from services.sandbox.app import create_app


@pytest.fixture()
def client():
    return TestClient(create_app())


@pytest.fixture()
def registry(client):
    from app.connectors.registry import ConnectorRegistry

    return ConnectorRegistry.build_default(base_url="", client=client)


def test_registry_registers_all_six_kinds_and_all_implemented(registry):
    assert registry.kinds() == SEEDED_KINDS
    caps = registry.capabilities()
    expected = {
        "ERP": ["catalog"],
        "OMS": ["orders"],
        "WMS": ["inventory", "warehouses", "inbound_batches", "receipts"],
        "CRM": ["customers"],
        "FINANCE": ["finance"],
        "CHANNEL": ["shops"],
    }
    for kind, domains in expected.items():
        assert caps[kind]["implemented"] is True
        assert caps[kind]["read_domains"] == domains
        assert caps[kind]["write_actions"] == []
        assert caps[kind]["receipt_query"] is False
        assert caps[kind]["import"] is True
        assert caps[kind]["auth_scope"] == ["tenant", "env"]
        assert caps[kind]["webhook"] is (kind in ("OMS", "CHANNEL"))


def test_sandbox_health_and_disabled_guard(monkeypatch, client):
    assert client.get("/health").json()["status"] == "ok"
    monkeypatch.setenv("SANDBOX_ENABLED", "0")
    resp = client.get("/v1/erp/capabilities")
    assert resp.status_code == 503
    assert resp.json()["error_code"] == "SANDBOX_DISABLED"


@pytest.mark.parametrize(
    ("kind", "domain", "expected_entity", "min_records"),
    [
        ("ERP", "catalog", "product", 16),
        ("OMS", "orders", "order", 8),
        ("WMS", "inventory", "inventory", 16),
        ("WMS", "warehouses", "warehouse", 2),
        ("WMS", "inbound_batches", "inbound_batch", 1),
        ("WMS", "receipts", "receipt", 2),
        ("CRM", "customers", "customer", 8),
        ("FINANCE", "finance", "finance_fee", 4),
        ("CHANNEL", "shops", "shop", 2),
    ],
)
def test_implemented_kind_contract(registry, kind, domain, expected_entity, min_records):
    adapter = registry.get(kind)
    tenant, env = "TNT-000001", "ENV-000001"

    conn = adapter.test_connection(tenant, env)
    assert conn["ok"] is True and conn["kind"] == kind

    caps = adapter.capabilities()
    assert caps == CONNECTOR_CAPABILITIES[kind]
    assert caps["read_domains"]

    page1 = adapter.pull_incremental(tenant, env, domain, limit=1)
    assert page1.domain == domain
    assert len(page1.records) == 1 and page1.has_more is True
    assert page1.next_cursor == "1"
    assert page1.records[0].entity_type == expected_entity
    assert page1.records[0].as_of == "2026-12-28T12:00:00+08:00"
    assert page1.records[0].source_updated_at

    page2 = adapter.pull_incremental(tenant, env, domain, cursor=page1.next_cursor, limit=1)
    assert len(page2.records) == 1
    assert page2.records[0].cursor == "2"

    all_records = adapter.read_domain(tenant, env, domain)
    assert len(all_records) >= min_records

    for method, args in (
        ("write_action", (tenant, env, "noop", {})),
        ("query_receipt", (tenant, env, "idem-1")),
    ):
        with pytest.raises(AppError) as exc_info:
            getattr(adapter, method)(*args)
        assert exc_info.value.code == ErrorCode.CONNECTOR_UNSUPPORTED

    if not caps["webhook"]:
        with pytest.raises(AppError) as exc_info:
            adapter.webhook_verify(tenant, env, {}, b"{}")
        assert exc_info.value.code == ErrorCode.CONNECTOR_UNSUPPORTED


@pytest.mark.parametrize("kind", ["FINANCE", "CHANNEL"])
def test_finance_and_channel_are_readable(registry, kind):
    adapter = registry.get(kind)
    caps = adapter.capabilities()
    assert caps["implemented"] is True
    assert adapter.test_connection("TNT-000001", "ENV-000001")["ok"] is True
    domain = caps["read_domains"][0]
    with pytest.raises(AppError) as exc_info2:
        adapter.pull_incremental("TNT-000001", "ENV-000001", "catalog")
    assert exc_info2.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    assert adapter.read_domain("TNT-000001", "ENV-000001", domain)


def test_unknown_kind_and_scope_and_domain_errors(registry, client):
    with pytest.raises(AppError) as exc_info:
        registry.get("UNKNOWN")
    assert exc_info.value.code == ErrorCode.CONNECTOR_NOT_FOUND

    assert client.get("/v1/unknown/capabilities").status_code == 404
    assert client.get(
        "/v1/erp/test-connection", params={"tenant_id": "TNT-000001", "env_id": "ENV-000003"}
    ).status_code == 404
    bad_domain = client.get(
        "/v1/wms/domains/catalog/records", params={"tenant_id": "TNT-000001", "env_id": "ENV-000001"}
    )
    assert bad_domain.status_code == 400
    bad_cursor = client.get(
        "/v1/wms/domains/inventory/records",
        params={"tenant_id": "TNT-000001", "env_id": "ENV-000001", "cursor": "abc"},
    )
    assert bad_cursor.status_code == 400