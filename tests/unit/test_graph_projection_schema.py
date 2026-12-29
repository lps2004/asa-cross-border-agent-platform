# -*- coding: utf-8 -*-
"""M8 unit: whitelist graph schema and deterministic pure projection mapping."""
from __future__ import annotations

import copy

import pytest

from app.domain.errors import AppError, ErrorCode
from app.graph.projection import collect_graph
from app.graph.schema import assert_label, assert_relationship

SNAPSHOT = {"snapshot_id": "SNP-X", "tenant_id": "TNT-000001", "env_id": "ENV-000001"}
SUPPLY = {
    "warehouses": [{"warehouse_id": "WH-US-01", "name": "US", "country": "US"}],
    "suppliers": [{"supplier_id": "SUP-01", "name": "S1", "country": "US", "currency": "USD"}],
    "skus": [{"sku_id": "SKU-1001", "title": "t", "category": "c", "warehouse_id": "WH-US-01",
              "supplier_id": "SUP-01", "unit_cost_cents": 1200, "moq": 10, "pack_size": 10, "active": 1}],
    "inventory": [{"snapshot_version": 1, "sku_id": "SKU-1001", "on_hand_qty": 12,
                   "in_transit_qty": 0, "reserved_qty": 0}],
    "purchase_orders": [],
    "purchase_order_lines": [],
}
TRADE = {"orders": [{"order_no": "SO-1", "status": "PAID", "paid_amount_cents": 100, "paid_at": "2026-11-20"}],
         "order_items": [{"order_no": "SO-1", "line_no": 1, "sku": "SKU-1001", "qty": 1,
                          "unit_price_cents": 100, "category": "c"}]}


def test_collect_graph_is_deterministic_and_never_invents_purchase_orders():
    first = collect_graph(SNAPSHOT, SUPPLY, TRADE)
    second = collect_graph(copy.deepcopy(SNAPSHOT), copy.deepcopy(SUPPLY), copy.deepcopy(TRADE))
    assert first == second and first["hash"] == second["hash"]
    assert first["label_counts"]["PurchaseOrder"] == 0
    assert first["label_counts"]["SKU"] == 1 and first["label_counts"]["SalesOrder"] == 1
    assert {e["type"] for e in first["edges"]} == {"HAS_ENV", "STORES", "SUPPLIED_BY", "CONTAINS_ORDER"}
    for node in first["nodes"]:
        assert assert_label(node["label"])
        for key in ("tenant_id", "env_id", "snapshot_id", "source_table", "source_pk", "source_version", "row_hash"):
            assert key in node["props"]
    for edge in first["edges"]:
        assert assert_relationship(edge["type"], edge["start_label"], edge["end_label"])
        assert len(edge["props"]["row_hash"]) == 64
    # Changing source row changes hash; no hidden state.
    changed = copy.deepcopy(SUPPLY)
    changed["inventory"][0]["on_hand_qty"] = 99
    assert collect_graph(SNAPSHOT, changed, TRADE)["hash"] != first["hash"]


def test_unknown_labels_and_relationship_endpoints_rejected():
    with pytest.raises(AppError) as exc:
        assert_label("User")
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError) as exc:
        assert_relationship("WROTE", "SKU", "Supplier")
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError):
        assert_relationship("SUPPLIED_BY", "Supplier", "SKU")