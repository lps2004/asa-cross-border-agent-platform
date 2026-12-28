# -*- coding: utf-8 -*-
"""Unit tests for M1 deterministic validation and fact-time staleness rules."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.quality.service import is_stale, validate_entity


def _order_payload(**overrides):
    payload = {
        "customer_id": "U-4001",
        "status": "DELIVERED",
        "goods_cents": 3000,
        "discount_cents": 200,
        "freight_cents": 599,
        "paid_cents": 3399,
        "items": [{"line_no": 1, "sku_id": "SKU-1001", "qty": 1, "unit_price_cents": 3000, "discount_share_cents": 200}],
    }
    payload.update(overrides)
    return payload


def test_validate_entity_accepts_all_four_baseline_shapes():
    assert validate_entity("product", {"title": "A", "category": "beauty", "warehouse_id": "WH-US-01", "supplier_id": "SUP-01", "unit_cost_cents": 1200}) is None
    assert validate_entity("inventory", {"warehouse_id": "WH-US-01", "on_hand_qty": 12, "in_transit_qty": 0, "reserved_qty": 0}) is None
    assert validate_entity("order", _order_payload()) is None
    assert validate_entity("customer", {"display_name": "买家"}) is None


def test_validate_entity_missing_and_conflict_and_unknown():
    missing = validate_entity("inventory", {"warehouse_id": "WH-US-01", "in_transit_qty": 0, "reserved_qty": 0})
    assert missing is not None and missing.issue_type == "MISSING" and "on_hand_qty" in missing.reasons[0]

    negative = validate_entity("inventory", {"warehouse_id": "WH-US-01", "on_hand_qty": 2, "in_transit_qty": 0, "reserved_qty": 5})
    assert negative is not None and negative.issue_type == "CONFLICT"

    bad_paid = validate_entity("order", _order_payload(paid_cents=1))
    assert bad_paid is not None and bad_paid.issue_type == "CONFLICT"

    unknown_status = validate_entity("order", _order_payload(status="LOST"))
    assert unknown_status is not None and unknown_status.issue_type == "UNKNOWN"

    no_name = validate_entity("customer", {"display_name": "  "})
    assert no_name is not None and no_name.issue_type == "MISSING"

    unknown_entity = validate_entity("shipment", {})
    assert unknown_entity is not None and unknown_entity.issue_type == "UNKNOWN"


def test_staleness_uses_fact_time_and_48h_threshold():
    ref = datetime(2026, 12, 28, 12, 0, 0)
    assert is_stale(None, ref) is True
    assert is_stale(ref - timedelta(hours=48), ref) is False
    assert is_stale(ref - timedelta(hours=48, seconds=1), ref) is True
    # New observed_at cannot rescue old fact time; caller passes as_of as reference.
    old_fact = datetime(2026, 12, 20, 10, 0, 0)
    assert is_stale(old_fact, ref) is True