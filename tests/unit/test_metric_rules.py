# -*- coding: utf-8 -*-
"""Unit tests for deterministic snapshot hash and metric definitions."""
from __future__ import annotations

from decimal import Decimal

from app.metrics.definitions import METRIC_DEFINITIONS
from app.metrics.service import compute_snapshot_hash


def _hash(sources=None, metrics=None, version=1):
    return compute_snapshot_hash(
        tenant_id="TNT-000001",
        env_id="ENV-000001",
        as_of="2026-12-28T12:00:00.000",
        version=version,
        sources=sources if sources is not None else [
            {"source_type": "PROJECTION", "source_id": "PRJ-1", "source_version": "v1:r1", "hash": "a" * 64},
            {"source_type": "RAW_RECORD", "source_id": "RAW-1", "source_version": "v1", "hash": "b" * 64},
        ],
        metrics=metrics if metrics is not None else [
            {"metric_key": "sku_available_qty", "metric_version": "v1", "dimension_key": "sku=SKU-1001", "value": Decimal("12"), "unit": "qty"},
        ],
    )


def test_snapshot_hash_is_deterministic_order_independent_and_decimal_equal():
    base = _hash()
    swapped_sources = [
        {"source_type": "RAW_RECORD", "source_id": "RAW-1", "source_version": "v1", "hash": "b" * 64},
        {"source_type": "PROJECTION", "source_id": "PRJ-1", "source_version": "v1:r1", "hash": "a" * 64},
    ]
    raw_float_style = [
        {"metric_key": "sku_available_qty", "metric_version": "v1", "dimension_key": "sku=SKU-1001", "value": "12.000000", "unit": "qty"},
    ]
    assert _hash(swapped_sources, raw_float_style) == base
    assert len(base) == 64


def test_snapshot_hash_changes_with_source_metric_or_version():
    base = _hash()
    changed_source = [
        {"source_type": "PROJECTION", "source_id": "PRJ-1", "source_version": "v1:r1", "hash": "c" * 64},
        {"source_type": "RAW_RECORD", "source_id": "RAW-1", "source_version": "v1", "hash": "b" * 64},
    ]
    changed_metric = [
        {"metric_key": "sku_available_qty", "metric_version": "v1", "dimension_key": "sku=SKU-1001", "value": Decimal("13"), "unit": "qty"},
    ]
    assert _hash(changed_source) != base
    assert _hash(metrics=changed_metric) != base
    assert _hash(version=2) != base


def test_metric_definitions_have_unique_keys_and_versions():
    keys = [(d["metric_key"], d["version"]) for d in METRIC_DEFINITIONS]
    assert len(keys) == len(set(keys))
    by_key = {d["metric_key"]: d for d in METRIC_DEFINITIONS}
    assert by_key["sku_available_qty"]["formula_text"] == "max(0, on_hand_qty - reserved_qty) + in_transit_qty"
    assert by_key["inventory_available_total"]["currency"] is None