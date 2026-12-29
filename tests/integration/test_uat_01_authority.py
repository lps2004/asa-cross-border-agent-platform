# -*- coding: utf-8 -*-
"""UAT-01: single active authority per domain; connectors without receipt query cannot enable writes."""
from __future__ import annotations

import pytest

from app.connectors.capabilities import capabilities_for
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"


def test_second_authority_same_domain_rejected_and_single_active(m5_db):
    svc = ConnectorService(m5_db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 主源", "http://127.0.0.1:8050")
    svc.register("CON-WMS-02", T1, E1, "WMS", "WMS 副本", "http://127.0.0.1:8050")
    svc.register("CON-ERP-01", T1, E1, "ERP", "ERP 源", "http://127.0.0.1:8050")
    svc.register("CON-WMS-T2", T2, E3, "WMS", "T2 主源", "http://127.0.0.1:8050")

    first = svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    assert first["active"] is True
    assert svc.get_authority(T1, E1, "inventory")["connector_id"] == "CON-WMS-01"

    with pytest.raises(AppError) as dup:
        svc.set_authority(T1, E1, "inventory", "CON-WMS-02")
    assert dup.value.code == ErrorCode.AUTHORITY_CONFLICT
    assert svc.get_authority(T1, E1, "inventory")["connector_id"] == "CON-WMS-01"

    # Wrong connector kind for a domain is rejected, not silently accepted.
    with pytest.raises(AppError) as wrong_kind:
        svc.set_authority(T1, E1, "inventory", "CON-ERP-01")
    assert wrong_kind.value.code == ErrorCode.INVALID_ARGUMENT

    # Another tenant/env is an independent single-authority scope.
    svc.set_authority(T2, E3, "inventory", "CON-WMS-T2")
    assert svc.get_authority(T2, E3, "inventory")["connector_id"] == "CON-WMS-T2"
    assert svc.get_authority(T1, E1, "inventory")["connector_id"] == "CON-WMS-01"


def test_no_receipt_query_capability_blocks_write_actions_and_custom_claim(m5_db):
    svc = ConnectorService(m5_db)
    svc.register("CON-OMS-01", T1, E1, "OMS", "OMS 沙箱", "http://127.0.0.1:8050")
    # Default connector has neither write_actions nor receipt_query.
    with pytest.raises(AppError) as write_err:
        svc.assert_capability("CON-OMS-01", "write_actions", "refund")
    assert write_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    with pytest.raises(AppError) as receipt_err:
        svc.assert_capability("CON-OMS-01", "receipt_query")
    assert receipt_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED

    # A connector cannot be registered claiming write actions without receipt_query.
    caps = capabilities_for("OMS")
    caps["write_actions"] = ["refund"]
    with pytest.raises(AppError) as reg_err:
        svc.register("CON-OMS-BAD", T1, E1, "OMS", "坏能力声明", "http://127.0.0.1:8050", capabilities=caps)
    assert reg_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    assert svc.get("CON-OMS-BAD") is None

    # Even if legacy DB rows declare a write action without receipt_query, gate fails closed.
    conn = __import__("tests.conftest", fromlist=["connect_root"]).connect_root(m5_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO connectors (connector_id, tenant_id, env_id, kind, name, base_url, secret_ref, "
                "status, capabilities_json, created_at) VALUES (%s,%s,%s,'OMS','遗留声明','http://127.0.0.1:8050',"
                "'env:ASA_SANDBOX_TOKEN','ACTIVE',%s,NOW(3))",
                ("CON-OMS-LEGACY", T1, E1,
                 '{"kind":"OMS","implemented":true,"read_domains":["orders"],"write_actions":["refund"],'
                 '"receipt_query":false,"webhook":true,"import":true,"auth_scope":["tenant","env"]}'),
            )
    finally:
        conn.close()
    with pytest.raises(AppError) as legacy_err:
        svc.assert_capability("CON-OMS-LEGACY", "write_actions", "refund")
    assert legacy_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED