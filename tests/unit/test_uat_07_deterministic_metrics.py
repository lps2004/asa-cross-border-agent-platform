# -*- coding: utf-8 -*-
"""UAT-07: identical snapshot + formula versions must yield identical metric values/hash."""
from __future__ import annotations

from app.metrics.definitions import METRIC_DEFINITIONS
from app.metrics.service import SnapshotService, compute_snapshot_hash
from app.rules.supply import (
    SupplyPolicy,
    SkuInput,
    build_plan,
    evaluate_sku,
)
from datetime import date, timedelta
from decimal import Decimal


def _same_snapshot_hash():
    return compute_snapshot_hash(
        tenant_id="TNT-000001",
        env_id="ENV-000001",
        as_of="2026-12-28T12:00:00.000",
        version=1,
        sources=[
            {"source_type": "PROJECTION", "source_id": "PRJ-1", "source_version": "v1:r1", "hash": "a" * 64},
            {"source_type": "RAW_RECORD", "source_id": "RAW-1", "source_version": "v1", "hash": "b" * 64},
        ],
        metrics=[
            {"metric_key": "sku_available_qty", "metric_version": "v1", "dimension_key": "sku=SKU-1001",
             "value": Decimal("12"), "unit": "qty"},
            {"metric_key": "inventory_available_total", "metric_version": "v1", "dimension_key": "",
             "value": Decimal("12"), "unit": "qty"},
        ],
    )


def test_identical_snapshot_and_metric_version_produce_identical_hash_and_values():
    first = _same_snapshot_hash()
    second = _same_snapshot_hash()
    assert first == second and len(first) == 64
    # Reordered input rows are normalized by semantic key.
    reordered = compute_snapshot_hash(
        tenant_id="TNT-000001",
        env_id="ENV-000001",
        as_of="2026-12-28T12:00:00.000",
        version=1,
        sources=[
            {"source_type": "RAW_RECORD", "source_id": "RAW-1", "source_version": "v1", "hash": "b" * 64},
            {"source_type": "PROJECTION", "source_id": "PRJ-1", "source_version": "v1:r1", "hash": "a" * 64},
        ],
        metrics=[
            {"metric_key": "inventory_available_total", "metric_version": "v1", "dimension_key": "",
             "value": "12.000000", "unit": "qty"},
            {"metric_key": "sku_available_qty", "metric_version": "v1", "dimension_key": "sku=SKU-1001",
             "value": "12.000000", "unit": "qty"},
        ],
    )
    assert reordered == first
    keys = {(d["metric_key"], d["version"]) for d in METRIC_DEFINITIONS}
    assert ("sku_available_qty", "v1") in keys


def test_identical_sku_inputs_and_policy_produce_identical_plan_and_calc_id():
    d0 = date(2026, 12, 28)
    sales = {d0 - timedelta(days=i): 2 for i in range(1, 29)}
    sku = SkuInput(
        sku_id="SKU-1001", warehouse_id="WH-US-01", supplier_id="SUP-01",
        unit_cost_cents=1200, moq=10, pack_size=10,
        on_hand_qty=12, in_transit_qty=0, reserved_qty=0,
        sales_by_date=sales, promo_dates=frozenset({date(2027, 1, 3)}),
    )
    policy = SupplyPolicy()
    ev1 = evaluate_sku(sku, policy, d0)
    ev2 = evaluate_sku(sku, policy, d0)
    assert ev1 == ev2
    plan1 = build_plan([ev1], policy, d0, warehouse_id="WH-US-01")
    plan2 = build_plan([ev2], policy, d0, warehouse_id="WH-US-01")
    assert plan1.plan_calc_id == plan2.plan_calc_id
    assert plan1.to_dict() == plan2.to_dict()
    assert SnapshotService is not None