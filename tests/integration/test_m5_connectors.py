# -*- coding: utf-8 -*-
"""M5 connector matrix: six families, authority gate, capability gate, scope isolation."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.connectors.registry import ConnectorRegistry
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.service import IngestionService
from services.sandbox.app import create_app

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"


@pytest.fixture()
def registry():
    return ConnectorRegistry.build_default(base_url="", client=TestClient(create_app()))


def _register_six(svc: ConnectorService) -> None:
    for kind, domains in (
        ("ERP", ["catalog"]),
        ("OMS", ["orders"]),
        ("WMS", ["inventory", "warehouses", "inbound_batches", "receipts"]),
        ("CRM", ["customers"]),
        ("FINANCE", ["finance"]),
        ("CHANNEL", ["shops"]),
    ):
        cid = f"CON-{kind}-01"
        svc.register(cid, T1, E1, kind, f"沙箱 {kind}", "http://127.0.0.1:8050")
        for domain in domains:
            svc.set_authority(T1, E1, domain, cid)


def test_six_connectors_register_test_connection_and_authority(m5_db, registry):
    svc = ConnectorService(m5_db)
    _register_six(svc)
    for kind, domain in (
        ("ERP", "catalog"), ("OMS", "orders"), ("WMS", "inventory"),
        ("WMS", "warehouses"), ("CRM", "customers"),
        ("FINANCE", "finance"), ("CHANNEL", "shops"),
    ):
        cid = f"CON-{kind}-01"
        result = svc.test_connection(cid, registry.get(kind))
        assert result["ok"] is True and result["kind"] == kind
        assert result["tenant_id"] == T1 and result["env_id"] == E1
        assert "secret_ref" not in result
        page = IngestionService(m5_db).pull(cid, registry.get(kind), domain, limit=5)
        assert page.records_received >= 2
        assert page.cursor_committed is True


def test_non_authority_and_scope_mismatch_fail_closed(m5_db, registry):
    svc = ConnectorService(m5_db)
    _register_six(svc)
    ing = IngestionService(m5_db)
    svc.register("CON-WMS-02", T1, E1, "WMS", "非权威副本", "http://127.0.0.1:8050")
    with pytest.raises(AppError) as exc:
        ing.pull("CON-WMS-02", registry.get("WMS"), "warehouses", limit=2)
    assert exc.value.code == ErrorCode.AUTHORITY_REQUIRED

    # Tenant-2 connector is invisible from a tenant-1 lookup; cross-env scope is 404.
    svc.register("CON-ERP-T2", T2, E3, "ERP", "租户二", "http://127.0.0.1:8050")
    assert svc.get("CON-ERP-T2")["tenant_id"] == T2
    with pytest.raises(AppError) as not_found:
        svc.test_connection("CON-ERP-T1-MISSING", registry.get("ERP"))
    assert not_found.value.code == ErrorCode.CONNECTOR_NOT_FOUND

    adapter = registry.get("ERP")
    with pytest.raises(AppError) as scope_err:
        adapter.test_connection(T1, E3)
    assert scope_err.value.code == ErrorCode.NOT_FOUND
    assert "TNT-000002" not in str(scope_err.value)


def test_capability_gate_rejects_undeclared_write_receipt_webhook(m5_db):
    svc = ConnectorService(m5_db)
    _register_six(svc)
    for cid in ("CON-ERP-01", "CON-OMS-01", "CON-WMS-01", "CON-CRM-01", "CON-FINANCE-01", "CON-CHANNEL-01"):
        with pytest.raises(AppError) as write_err:
            svc.assert_capability(cid, "write_actions", "create_order")
        assert write_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
        with pytest.raises(AppError) as receipt_err:
            svc.assert_capability(cid, "receipt_query")
        assert receipt_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
        assert svc.assert_capability(cid, "import")["import"] is True

    assert svc.assert_capability("CON-OMS-01", "webhook")["webhook"] is True
    assert svc.assert_capability("CON-CHANNEL-01", "webhook")["webhook"] is True
    with pytest.raises(AppError) as wh_err:
        svc.assert_capability("CON-ERP-01", "webhook")
    assert wh_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    with pytest.raises(AppError) as dom_err:
        svc.assert_capability("CON-WMS-01", "read_domains", "shops")
    assert dom_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    assert svc.assert_capability("CON-WMS-01", "read_domains", "warehouses")["implemented"] is True


def test_disabled_connector_cannot_probe(m5_db, registry):
    svc = ConnectorService(m5_db)
    svc.register("CON-ERP-DIS", T1, E1, "ERP", "停用", "http://127.0.0.1:8050", status="DISABLED")
    with pytest.raises(AppError) as exc:
        svc.test_connection("CON-ERP-DIS", registry.get("ERP"))
    assert exc.value.code == ErrorCode.CONNECTOR_DISABLED
    with pytest.raises(AppError) as cap_exc:
        svc.assert_capability("CON-ERP-DIS", "import")
    assert cap_exc.value.code == ErrorCode.CONNECTOR_DISABLED