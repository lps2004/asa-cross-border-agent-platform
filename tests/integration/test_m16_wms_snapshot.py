# -*- coding: utf-8 -*-
"""M16-T3: read-only WMS snapshot builder + v4 workbench integration."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable

import pytest

from app.connectors.capabilities import CONNECTOR_CAPABILITIES
from app.connectors.ports import ConnectorRecord
from app.domain.errors import AppError, ErrorCode
from services.sandbox.fixtures import domain_records
from services.supply.service import SupplyService
from services.supply.wms_snapshot import WmsSnapshotBuilder
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


class _FixturesWmsAdapter:
    kind = "WMS"

    def __init__(
        self,
        *,
        mutate_inventory: Callable[[dict[str, Any]], None] | None = None,
        caps: dict[str, Any] | None = None,
    ) -> None:
        self._mutate_inventory = mutate_inventory
        self._caps = deepcopy(caps or CONNECTOR_CAPABILITIES["WMS"])

    def capabilities(self) -> dict[str, Any]:
        return deepcopy(self._caps)

    def read_domain(self, tenant_id: str, env_id: str, data_domain: str, params=None) -> list[ConnectorRecord]:
        records = domain_records(data_domain)
        if data_domain == "inventory" and self._mutate_inventory is not None:
            self._mutate_inventory(records[0]["payload"])
        return [
            ConnectorRecord(
                entity_type=r["entity_type"], external_id=r["external_id"], payload=dict(r["payload"]),
                source_updated_at=r["source_updated_at"], as_of=r["as_of"], cursor=r["cursor"],
            )
            for r in records
        ]

    def write_action(self, *args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("WMS snapshot builder must not perform write actions")


def _count_snapshots(db: str) -> int:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM inventory_snapshots")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _count_table(db: str, table: str) -> int:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{table}`")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def test_builder_imports_wms_sandbox_facts_and_workbench_v4_consumes_them(m4_env):
    db = m4_env["supply_db"]
    adapter = _FixturesWmsAdapter()
    assert adapter.capabilities()["write_actions"] == []
    info = WmsSnapshotBuilder(database=db).build_snapshot(T1, E1, as_of=AS_OF, adapter=adapter)
    assert info["snapshot_version"] == 2 and info["snapshot_schema"] == 2
    assert info["source_system"] == "wms_sandbox"
    assert info["source_ref"] == f"wms_sandbox:{T1}:{E1}"
    assert info["item_count"] == 16 and info["batch_count"] == 2 and info["receipt_count"] == 2
    assert info["frozen_qty_total"] == 5 and info["unusable_qty_total"] == 1
    assert info["as_of"] == "2026-12-28T12:00:00.000"

    svc = SupplyService(database=db)
    snap = svc.get_snapshot("WH-US-01", as_of=AS_OF)
    assert snap["snapshot_version"] == 2 and snap["snapshot_schema"] == 2
    assert snap["snapshot_hash"] == info["snapshot_hash"]
    assert snap["source_system"] == "wms_sandbox"
    by_sku = {item["sku_id"]: item for item in snap["items"]}
    assert by_sku["SKU-1001"]["on_hand_qty"] == 12
    assert by_sku["SKU-1001"]["frozen_qty"] == 2 and by_sku["SKU-1001"]["unusable_qty"] == 1
    assert by_sku["SKU-1001"]["available_qty"] == 12  # legacy v1 metric field preserved
    assert by_sku["SKU-1001"]["sellable_qty"] == 9
    assert by_sku["SKU-1005"]["frozen_qty"] == 3 and by_sku["SKU-1005"]["sellable_qty"] == 35
    assert by_sku["SKU-1015"]["in_transit_qty"] == 8

    workbench = svc.replenishment_workbench("WH-US-01", as_of=AS_OF)
    assert workbench["policy_version"] == "SP-2027-03-v4"
    assert workbench["snapshot_version"] == 2 and workbench["snapshot_schema"] == 2
    lines = {line["sku_id"]: line for line in workbench["lines"]}
    s1001 = lines["SKU-1001"]
    assert s1001["available_now"] == 9 and s1001["sellable_qty"] == 9
    assert s1001["frozen_qty"] == 2 and s1001["unusable_qty"] == 1
    assert s1001["supply_blocked"] is True
    assert set(s1001["block_reasons"]) == {"RECEIVING_DISCREPANCY", "QUALITY_DISCREPANCY"}
    assert s1001["suggested_qty"] == 0 and s1001["est_cost_cents"] == 0
    assert s1001["receipt_facts"][0]["receipt_id"] == "RCV-1001"
    assert s1001["receipt_facts"][0]["shortage_qty"] == 2
    assert {"RECEIVING_DISCREPANCY", "QUALITY_DISCREPANCY"} <= {w["code"] for w in s1001["supply_warnings"]}

    s1005 = lines["SKU-1005"]
    assert s1005["available_now"] == 35 and s1005["frozen_qty"] == 3
    assert s1005["supply_blocked"] is False and s1005["block_reasons"] == []
    assert s1005["suggested_qty"] == 20  # available 35 vs canonical 38 -> gap crosses pack boundary
    assert s1005["receipt_facts"][0]["inspection_status"] == "PASSED"
    assert s1005["receipt_facts"][0]["blocked"] is False

    s1015 = lines["SKU-1015"]
    assert s1015["in_transit_qty"] == 8 and s1015["in_transit_batch_total_qty"] == 8
    assert s1015["unallocated_in_transit_qty"] == 0 and s1015["in_transit_mismatch"] is False
    assert s1015["in_transit_batches"][0]["batch_id"] == "B-1015-ETA"
    assert s1015["in_transit_batches"][0]["status"] == "ON_TIME"

    summary = workbench["summary"]
    assert summary["supply_blocked_sku_count"] == 1
    assert summary["receiving_discrepancy_sku_count"] == 1
    assert summary["quality_discrepancy_sku_count"] == 1
    assert summary["pending_inspection_sku_count"] == 0
    assert summary["frozen_qty_total"] == 5 and summary["unusable_qty_total"] == 1
    assert f"snapshot:2:inventory_receipt_facts" in workbench["citations"]
    assert f"inventory_receipt_facts:2:SKU-1001:RCV-1001" in workbench["citations"]

    de = svc.replenishment_workbench("WH-DE-01", as_of=AS_OF)
    assert all(line["supply_blocked"] is False for line in de["lines"])
    assert all(line["frozen_qty"] == 0 and line["unusable_qty"] == 0 for line in de["lines"])
    # canonical snapshot v1 and frozen legacy v1/v2/v3 outputs remain intact
    assert _count_snapshots(db) == 2


def test_schema2_hash_detects_fact_tampering_without_breaking_schema1(m4_env):
    db = m4_env["supply_db"]
    WmsSnapshotBuilder(database=db).build_snapshot(T1, E1, as_of=AS_OF, adapter=_FixturesWmsAdapter())
    svc = SupplyService(database=db)
    # canonical v1 hash still verifies
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE inventory_receipt_facts SET qualified_qty=8 WHERE snapshot_version=2 AND receipt_id='RCV-1001'")
    finally:
        conn.close()
    # 8 qualified <= 8 received so DB check passes; hash must fail
    with pytest.raises(AppError) as exc:
        svc.get_snapshot("WH-US-01", as_of=AS_OF)
    assert exc.value.code == ErrorCode.SNAPSHOT_CONFLICT


@pytest.mark.parametrize(
    ("mutate", "expected_text"),
    [
        (lambda p: p.pop("on_hand_qty"), "on_hand_qty"),
        (lambda p: p.update({"reserved_qty": 11, "frozen_qty": 1, "unusable_qty": 1}), "exceeds on_hand_qty"),
        (lambda p: p.update({"sku": "SKU-9999"}), "unknown SKU"),
        (lambda p: p.update({"warehouse_id": "WH-XX-99"}), "not present in WMS warehouses"),
    ],
)
def test_builder_rejects_invalid_wms_facts_and_leaves_no_partial_snapshot(m4_env, mutate, expected_text):
    db = m4_env["supply_db"]
    with pytest.raises(AppError) as exc:
        WmsSnapshotBuilder(database=db).build_snapshot(
            T1, E1, as_of=AS_OF, adapter=_FixturesWmsAdapter(mutate_inventory=mutate),
        )
    assert exc.value.code == ErrorCode.QUALITY_BLOCKED
    assert expected_text in str(exc.value)
    assert _count_snapshots(db) == 1
    assert _count_table(db, "inventory_receipt_facts") == 0
    assert _count_table(db, "inventory_inbound_batches") == 0


def test_builder_requires_read_only_wms_domains_capability(m4_env):
    db = m4_env["supply_db"]
    legacy_caps = deepcopy(CONNECTOR_CAPABILITIES["WMS"])
    legacy_caps["read_domains"] = ["inventory", "warehouses"]
    with pytest.raises(AppError) as exc:
        WmsSnapshotBuilder(database=db).build_snapshot(
            T1, E1, as_of=AS_OF, adapter=_FixturesWmsAdapter(caps=legacy_caps),
        )
    assert exc.value.code == ErrorCode.CONNECTOR_UNSUPPORTED
    assert "inbound_batches" in str(exc.value) and "receipts" in str(exc.value)
    assert _count_snapshots(db) == 1


def test_schema2_second_import_appends_new_version_and_can_build_v4_from_scratch(m4_env):
    db = m4_env["supply_db"]
    builder = WmsSnapshotBuilder(database=db)
    adapter = _FixturesWmsAdapter()
    first = builder.build_snapshot(T1, E1, as_of=AS_OF, adapter=adapter)
    second = builder.build_snapshot(T1, E1, as_of=AS_OF, adapter=adapter)
    assert (first["snapshot_version"], second["snapshot_version"]) == (2, 3)
    assert first["snapshot_hash"] != second["snapshot_hash"]  # hash covers version
    assert _count_snapshots(db) == 3
    snap = SupplyService(database=db).get_snapshot("WH-US-01", as_of=AS_OF)
    assert snap["snapshot_version"] == 3
    assert snap["snapshot_schema"] == 2