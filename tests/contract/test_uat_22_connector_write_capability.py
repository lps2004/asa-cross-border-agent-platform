# -*- coding: utf-8 -*-
"""UAT-22 contract: connectors lacking idempotency/receipt-query capability cannot enable writes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.connectors.capabilities import CONNECTOR_CAPABILITIES, capabilities_for
from app.connectors.registry import ConnectorRegistry
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.service import IngestionService
from services.sandbox.app import create_app

T1, E1 = "TNT-000001", "ENV-000001"


@pytest.fixture()
def registry():
    return ConnectorRegistry.build_default(base_url="", client=TestClient(create_app()))


def _register_six(svc: ConnectorService) -> None:
    for kind, domain in (
        ("ERP", "catalog"), ("OMS", "orders"), ("WMS", "inventory"),
        ("CRM", "customers"), ("FINANCE", "finance"), ("CHANNEL", "shops"),
    ):
        cid = f"CON-{kind}-01"
        svc.register(cid, T1, E1, kind, f"{kind} 沙箱", "http://127.0.0.1:8050")
        svc.set_authority(T1, E1, domain, cid)


def test_all_six_kinds_declare_no_write_or_receipt_capability_and_reject_writes(m5_db, registry):
    svc = ConnectorService(m5_db)
    _register_six(svc)
    for kind, caps in CONNECTOR_CAPABILITIES.items():
        assert caps["write_actions"] == []
        assert caps["receipt_query"] is False
        cid = f"CON-{kind}-01"
        with pytest.raises(AppError) as write_gate:
            svc.assert_capability(cid, "write_actions", "refund")
        assert write_gate.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
        with pytest.raises(AppError) as receipt_gate:
            svc.assert_capability(cid, "receipt_query")
        assert receipt_gate.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
        adapter = registry.get(kind)
        with pytest.raises(AppError) as write_adapter:
            adapter.write_action(T1, E1, "refund", {"order_id": "SO-1"})
        assert write_adapter.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
        with pytest.raises(AppError) as receipt_adapter:
            adapter.query_receipt(T1, E1, "idem-1")
        assert receipt_adapter.value.code == ErrorCode.CONNECTOR_UNSUPPORTED


def test_claiming_write_without_receipt_query_is_rejected_not_retried_manually(m5_db):
    svc = ConnectorService(m5_db)
    for kind, domain in (("OMS", "orders"), ("ERP", "catalog")):
        caps = capabilities_for(kind)
        caps["write_actions"] = ["refund"]
        with pytest.raises(AppError) as err:
            svc.register(f"CON-{kind}-BAD", T1, E1, kind, "缺回执能力", "http://127.0.0.1:8050", capabilities=caps)
        assert err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
        assert svc.get(f"CON-{kind}-BAD") is None

    # Missing query capability means no automated write path exists; no manual retry substitute.
    svc.register("CON-OMS-01", T1, E1, "OMS", "OMS 沙箱", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "orders", "CON-OMS-01")
    with pytest.raises(AppError) as cap_err:
        svc.assert_capability("CON-OMS-01", "write_actions", "create_order")
    assert cap_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    # Read/import path still works without write capability.
    assert svc.assert_capability("CON-OMS-01", "import")["import"] is True
    page = IngestionService(m5_db).pull("CON-OMS-01", ConnectorRegistry.build_default(
        base_url="", client=TestClient(create_app())
    ).get("OMS"), "orders", limit=1)
    assert page.records_received == 1 and page.raw_inserted == 1