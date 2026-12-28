# -*- coding: utf-8 -*-
"""M1: connector registry / single active authority / incremental pull+cursor."""
from __future__ import annotations

import pymysql
import pytest
from fastapi.testclient import TestClient

from app.connectors.ports import ConnectorRecord, PullPage
from app.connectors.registry import ConnectorRegistry
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.service import IngestionService
from services.sandbox.app import create_app
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
T2, E3 = "TNT-000002", "ENV-000003"


class FakeAdapter:
    def __init__(self, kind: str, records: list[ConnectorRecord], domain: str = "inventory", next_cursor: str = "fake-1"):
        self.kind = kind
        self.records = records
        self.domain = domain
        self.next_cursor = next_cursor
        self.calls: list[str | None] = []

    def test_connection(self, tenant_id, env_id):
        return {"ok": True}

    def capabilities(self):
        return {"implemented": True, "read_domains": [self.domain]}

    def pull_incremental(self, tenant_id, env_id, data_domain, *, cursor=None, limit=100):
        self.calls.append(cursor)
        return PullPage(domain=self.domain, records=tuple(self.records[:limit]), next_cursor=self.next_cursor, has_more=False)

    def webhook_verify(self, *a, **k):
        raise NotImplementedError

    def read_domain(self, *a, **k):
        return []

    def write_action(self, *a, **k):
        raise NotImplementedError

    def query_receipt(self, *a, **k):
        raise NotImplementedError


@pytest.fixture()
def registry():
    return ConnectorRegistry.build_default(base_url="", client=TestClient(create_app()))


def _register_base_connectors(svc: ConnectorService):
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    svc.register("CON-WMS-02", T1, E1, "WMS", "WMS 沙箱 2", "http://127.0.0.1:8050")
    svc.register("CON-ERP-01", T1, E1, "ERP", "ERP 沙箱", "http://127.0.0.1:8050")
    svc.register("CON-WMS-T2", T2, E3, "WMS", "WMS 租户二", "http://127.0.0.1:8050")


def test_register_connector_and_single_active_authority(m1_db, root_db):
    svc = ConnectorService(m1_db)
    _register_base_connectors(svc)

    with pytest.raises(AppError) as dup:
        svc.register("CON-WMS-01", T1, E1, "WMS", "重复", "http://127.0.0.1:8050")
    assert dup.value.code == ErrorCode.INVALID_ARGUMENT

    auth = svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    assert auth["active"] is True
    assert svc.get_authority(T1, E1, "inventory")["connector_id"] == "CON-WMS-01"

    with pytest.raises(AppError) as conflict:
        svc.set_authority(T1, E1, "inventory", "CON-WMS-02")
    assert conflict.value.code == ErrorCode.AUTHORITY_CONFLICT

    with pytest.raises(AppError) as bad_kind:
        svc.set_authority(T1, E1, "inventory", "CON-ERP-01")
    assert bad_kind.value.code == ErrorCode.INVALID_ARGUMENT

    # Other tenant/env same domain is an independent authority.
    svc.set_authority(T2, E3, "inventory", "CON-WMS-T2")
    assert svc.get_authority(T2, E3, "inventory")["connector_id"] == "CON-WMS-T2"

    # DB unique active_key backstop rejects bypassing service.
    with pytest.raises(pymysql.err.IntegrityError):
        with root_db.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{m1_db}`.connector_authority
                  (authority_id, tenant_id, env_id, data_domain, connector_id, active, created_at)
                VALUES ('AUT-BYPASS', %s, %s, 'inventory', 'CON-WMS-02', 1, NOW(3))
                """,
                (T1, E1),
            )


def test_incremental_pull_versions_and_cursor_commit(m1_db, registry):
    svc = ConnectorService(m1_db)
    _register_base_connectors(svc)
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")

    ing = IngestionService(m1_db)
    wms = registry.get("WMS")

    s1 = ing.pull("CON-WMS-01", wms, "inventory", limit=2)
    assert (s1.records_received, s1.raw_inserted, s1.raw_unchanged) == (2, 2, 0)
    assert (s1.previous_cursor, s1.next_cursor, s1.has_more) == (None, "2", True)
    assert ing.get_cursor("CON-WMS-01", "inventory") == "2"

    s2 = ing.pull("CON-WMS-01", wms, "inventory", limit=2)
    assert (s2.previous_cursor, s2.next_cursor, s2.raw_inserted) == ("2", "4", 2)
    assert ing.get_cursor("CON-WMS-01", "inventory") == "4"

    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT raw_id, external_id, version, payload_hash, source_updated_at, as_of FROM raw_records ORDER BY external_id")
            rows = cur.fetchall()
            assert len(rows) == 4
            assert {r[2] for r in rows} == {1}
            assert all(len(r[3]) == 64 for r in rows)
            assert rows[0][4] is not None and rows[0][5] is not None
            # reset cursor to replay the same page -> hash dedup, no new raw version
            cur.execute("UPDATE sync_cursors SET cursor_value=NULL WHERE connector_id='CON-WMS-01'")
    finally:
        root.close()

    s3 = ing.pull("CON-WMS-01", wms, "inventory", limit=2)
    assert (s3.records_received, s3.raw_inserted, s3.raw_unchanged) == (2, 0, 2)
    assert (s3.previous_cursor, s3.next_cursor) == (None, "2")

    changed = ConnectorRecord(
        entity_type="inventory",
        external_id="WMS-SKU-1001",
        payload={"warehouse_id": "WH-US-01", "on_hand_qty": 15, "in_transit_qty": 0, "reserved_qty": 0},
        source_updated_at="2026-12-28T11:00:00+08:00",
        as_of="2026-12-28T12:00:00+08:00",
        cursor="1",
    )
    fake = FakeAdapter("WMS", [changed], next_cursor="fake-9")
    s4 = ing.pull("CON-WMS-01", fake, "inventory", limit=10)
    assert (s4.raw_inserted, s4.raw_unchanged, s4.next_cursor) == (1, 0, "fake-9")
    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute(
                "SELECT version FROM raw_records WHERE connector_id='CON-WMS-01' AND external_id='WMS-SKU-1001' ORDER BY version"
            )
            assert [r[0] for r in cur.fetchall()] == [1, 2]
    finally:
        root.close()


def test_non_authority_disabled_and_rollback_semantics(m1_db, registry):
    svc = ConnectorService(m1_db)
    _register_base_connectors(svc)
    svc.register("CON-WMS-DIS", T1, E1, "WMS", "禁用", "http://127.0.0.1:8050", status="DISABLED")
    svc.register("CON-FIN-01", T1, E1, "FINANCE", "财务占位", "http://127.0.0.1:8050")

    ing = IngestionService(m1_db)
    wms = registry.get("WMS")

    with pytest.raises(AppError) as no_auth:
        ing.pull("CON-WMS-01", wms, "inventory", limit=2)
    assert no_auth.value.code == ErrorCode.AUTHORITY_REQUIRED
    assert ing.get_cursor("CON-WMS-01", "inventory") is None

    with pytest.raises(AppError) as disabled:
        ing.pull("CON-WMS-DIS", wms, "inventory", limit=2)
    assert disabled.value.code == ErrorCode.CONNECTOR_DISABLED

    with pytest.raises(AppError) as finance:
        ing.pull("CON-FIN-01", registry.get("FINANCE"), "catalog", limit=2)
    assert finance.value.code == ErrorCode.CONNECTOR_UNSUPPORTED

    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    good = ConnectorRecord("inventory", "WMS-SKU-1001", {"warehouse_id": "WH-US-01", "on_hand_qty": 12, "in_transit_qty": 0, "reserved_qty": 0}, "2026-12-28T10:00:00+08:00", "2026-12-28T12:00:00+08:00", "1")
    bad = ConnectorRecord("inventory", "", {"on_hand_qty": 1}, "2026-12-28T10:00:00+08:00", "2026-12-28T12:00:00+08:00", "2")
    with pytest.raises(AppError) as bad_shape:
        ing.pull("CON-WMS-01", FakeAdapter("WMS", [good, bad]), "inventory", limit=10)
    assert bad_shape.value.code == ErrorCode.INVALID_ARGUMENT
    assert ing.get_cursor("CON-WMS-01", "inventory") is None
    root = connect_root(m1_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM raw_records")
            assert cur.fetchone()[0] == 0
    finally:
        root.close()