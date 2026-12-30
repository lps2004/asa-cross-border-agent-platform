# -*- coding: utf-8 -*-
"""M15 unit tests: SP-2027-02-v3 replenishment with in-transit batch ETA."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.domain.errors import AppError, ErrorCode
from app.fixtures import synthetic as F
from app.rules.replenishment_v2 import ReplenishmentPolicyV2, SkuInputV2, evaluate_sku_v2
from app.rules.replenishment_v3 import (
    InboundBatch,
    ReplenishmentPolicyV3,
    SkuInputV3,
    build_workbench_v3,
    evaluate_sku_v3,
)
from tests.unit.test_uat_11_replenishment_golden import _all_seed_inputs

D0 = date(2026, 12, 28)
SALES = {D0 - timedelta(days=i): 2 for i in range(1, 29)}


def _sku1001(
    batches: tuple[InboundBatch, ...] = (),
    *,
    in_transit_qty: int | None = None,
    on_hand_qty: int = 12,
    reserved_qty: int = 0,
) -> SkuInputV3:
    if in_transit_qty is None:
        in_transit_qty = sum(b.qty for b in batches)
    return SkuInputV3(
        sku_id="SKU-1001",
        title="合成商品 SKU-1001",
        warehouse_id="WH-US-01",
        supplier_id="SUP-01",
        unit_cost_cents=F.SKU_UNIT_COST_CENTS["SKU-1001"],
        moq=10,
        pack_size=10,
        on_hand_qty=on_hand_qty,
        in_transit_qty=in_transit_qty,
        reserved_qty=reserved_qty,
        sales_by_date=SALES,
        promo_flag_dates=frozenset(),
        calendar_promo_dates=frozenset({date(2027, 1, 3)}),
        inbound_batches=batches,
    )


def _codes(e) -> set[str]:
    return {w["code"] for w in e.supply_warnings}


def test_v3_policy_defaults_and_version():
    policy = ReplenishmentPolicyV3()
    assert policy.version == "SP-2027-02-v3"
    assert policy.projection_days == 37
    assert policy.to_dict()["version"] == "SP-2027-02-v3"


def test_zero_in_transit_canonical_matches_frozen_v2_numbers():
    """Compatibility baseline: with no batches/zero transit v3 == v2 on all core fields."""
    policy_v2 = ReplenishmentPolicyV2()
    policy_v3 = ReplenishmentPolicyV3()
    fields = (
        "effective_supply", "forecast_14d", "safety_stock", "target_qty", "gap_qty",
        "coverage_days", "classification", "rounded_gap", "suggested_qty", "transport",
        "lead_time_days", "arrival_date", "stockout_date", "stockout_after_plan_date",
        "latest_order_date", "order_urgent", "est_cost_cents",
    )
    checked = 0
    for sku in _all_seed_inputs():
        if sku.warehouse_id != "WH-US-01":
            continue
        kw = dict(
            sku_id=sku.sku_id, warehouse_id=sku.warehouse_id, supplier_id=sku.supplier_id,
            unit_cost_cents=sku.unit_cost_cents, moq=sku.moq, pack_size=sku.pack_size,
            on_hand_qty=sku.on_hand_qty, in_transit_qty=sku.in_transit_qty,
            reserved_qty=sku.reserved_qty, sales_by_date=sku.sales_by_date,
            promo_flag_dates=frozenset(), calendar_promo_dates=sku.promo_dates, title="",
        )
        old = evaluate_sku_v2(SkuInputV2(**kw), policy_v2, D0)
        new = evaluate_sku_v3(SkuInputV3(**kw, inbound_batches=()), policy_v3, D0)
        for field in fields:
            assert getattr(new, field) == getattr(old, field), f"{sku.sku_id}.{field}"
        assert new.on_time_in_transit_qty == new.late_in_transit_qty == 0
        checked += 1
    assert checked == 8

    e = evaluate_sku_v3(_sku1001(), policy_v3, D0)
    assert (e.forecast_14d, e.safety_stock, e.target_qty, e.gap_qty) == (29, 17, 46, 34)
    assert e.suggested_qty == 40 and e.stockout_date == date(2027, 1, 3)
    assert _codes(e) == {"ARRIVAL_AFTER_STOCKOUT"}


def test_late_batch_beyond_horizon_does_not_prevent_stockout_or_reduce_order():
    policy_v2 = ReplenishmentPolicyV2()
    policy_v3 = ReplenishmentPolicyV3()
    batch = InboundBatch(batch_id="B-LATE", qty=40, eta_date=date(2027, 1, 20), transport_mode="sea")

    # Frozen v2 wrongly sees 12 + 40 = 52 supply > target 46 -> HEALTHY / 0 suggestion.
    old = evaluate_sku_v2(SkuInputV2(
        sku_id="SKU-1001", warehouse_id="WH-US-01", supplier_id="SUP-01",
        unit_cost_cents=F.SKU_UNIT_COST_CENTS["SKU-1001"], moq=10, pack_size=10,
        on_hand_qty=12, in_transit_qty=40, reserved_qty=0, sales_by_date=SALES,
        calendar_promo_dates=frozenset({date(2027, 1, 3)}),
    ), policy_v2, D0)
    assert old.classification == "HEALTHY" and old.suggested_qty == 0

    e = evaluate_sku_v3(_sku1001((batch,)), policy_v3, D0)
    assert e.available_now == 12
    assert e.effective_supply == 12 and e.counted_in_transit_qty == 0
    assert e.late_in_transit_qty == 40 and e.on_time_in_transit_qty == 0
    assert e.stockout_date == date(2027, 1, 3)
    assert e.classification == "STOCKOUT_RISK"
    assert e.gap_qty == 34 and e.bridge_gap_qty == 16.5 and e.suggested_qty == 40
    assert e.arrival_date == date(2027, 1, 4)
    assert e.arrival_after_stockout is True and e.pre_arrival_stockout_days == 1
    assert e.in_transit_batches[0]["status"] == "LATE"
    assert e.in_transit_batches[0]["late_days"] == 17
    assert _codes(e) == {"LATE_IN_TRANSIT", "ARRIVAL_AFTER_STOCKOUT"}


def test_late_batch_inside_horizon_requires_bridge_order_and_does_not_cover_stockout():
    e = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-LATE-IN", qty=40, eta_date=date(2027, 1, 10)),)),
        ReplenishmentPolicyV3(), D0,
    )
    # Stockout still happens on Jan 3 before the Jan 10 batch arrives.
    assert e.stockout_date == date(2027, 1, 3)
    # The Jan 10 batch still counts toward the 14-day plan-end target (52 > 46)...
    assert e.counted_in_transit_qty == 40
    assert e.gap_qty == -6
    assert e.bridge_gap_qty == 14.5
    # ...but the order must bridge the arrival-to-horizon deficit (ceil 14.5 -> pack 20).
    assert e.required_qty_raw == 14.5
    assert e.suggested_qty == 20
    assert e.classification == "STOCKOUT_RISK"
    assert e.stockout_after_plan_date == date(2027, 1, 3)
    assert e.in_transit_batches[0]["status"] == "LATE"
    assert e.in_transit_batches[0]["late_days"] == 7
    assert _codes(e) == {"LATE_IN_TRANSIT", "ARRIVAL_AFTER_STOCKOUT"}


def test_batch_arriving_before_stockout_is_counted_and_prevents_order():
    e = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-ON", qty=40, eta_date=date(2027, 1, 2)),)),
        ReplenishmentPolicyV3(), D0,
    )
    assert e.stockout_date != date(2027, 1, 3)
    assert e.stockout_date == date(2027, 1, 22)
    assert e.on_time_in_transit_qty == 40 and e.late_in_transit_qty == 0
    assert e.counted_in_transit_qty == 40
    assert e.effective_supply == 52 and e.gap_qty == -6
    assert e.required_qty_raw == 0 and e.suggested_qty == 0
    assert e.classification == "HEALTHY"
    assert e.in_transit_batches[0]["status"] == "ON_TIME"
    assert _codes(e) == set()
    # Projection marks the batch arrival separately from a suggested-order arrival.
    day5 = e.projection[5]
    assert day5["date"] == "2027-01-02"
    assert day5["inbound_arrival_qty"] == 40 and day5["arrival_qty"] == 0
    assert day5["baseline_qty"] == 40.0


def test_unbatched_overdue_mismatch_and_beyond_projection_are_excluded_with_warnings():
    policy = ReplenishmentPolicyV3()

    unbatched = evaluate_sku_v3(_sku1001(in_transit_qty=5), policy, D0)
    assert unbatched.unallocated_in_transit_qty == 5
    assert unbatched.effective_supply == 12 and unbatched.suggested_qty == 40
    assert "UNBATCHED_IN_TRANSIT" in _codes(unbatched)

    overdue = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-OLD", qty=20, eta_date=date(2026, 12, 25)),)),
        policy, D0,
    )
    assert overdue.overdue_in_transit_qty == 20
    assert overdue.effective_supply == 12 and overdue.suggested_qty == 40
    assert overdue.in_transit_batches[0]["status"] == "OVERDUE"
    assert "OVERDUE_IN_TRANSIT" in _codes(overdue)

    mismatch = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-BAD", qty=15, eta_date=date(2027, 1, 2)),), in_transit_qty=10),
        policy, D0,
    )
    assert mismatch.in_transit_mismatch is True
    assert mismatch.in_transit_batch_total_qty == 15
    assert mismatch.unallocated_in_transit_qty == 0
    assert mismatch.effective_supply == 12 and mismatch.suggested_qty == 40
    assert mismatch.in_transit_batches[0]["status"] == "MISMATCH"
    assert "IN_TRANSIT_MISMATCH" in _codes(mismatch)

    beyond = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-FAR", qty=10, eta_date=date(2027, 2, 15)),)),
        policy, D0,
    )
    assert beyond.beyond_projection_in_transit_qty == 10
    assert beyond.effective_supply == 12 and beyond.suggested_qty == 40
    assert beyond.in_transit_batches[0]["status"] == "BEYOND_PROJECTION"
    assert "INBOUND_BEYOND_PROJECTION" in _codes(beyond)


def test_after_horizon_batch_with_late_stockout_is_not_counted_in_target():
    # on_hand 62 keeps the warehouse covered until ~Jan 27; a batch arriving
    # Jan 20 (after the 14-day horizon but before stockout) is AFTER_HORIZON.
    e = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-AFTER", qty=10, eta_date=date(2027, 1, 20)),), on_hand_qty=62),
        ReplenishmentPolicyV3(), D0,
    )
    assert e.after_horizon_in_transit_qty == 10
    assert e.on_time_in_transit_qty == 0 and e.counted_in_transit_qty == 0
    assert e.in_transit_batches[0]["status"] == "AFTER_HORIZON"
    assert "INBOUND_AFTER_HORIZON" in _codes(e)


def test_transport_choice_uses_baseline_stockout_date_not_static_coverage():
    policy = ReplenishmentPolicyV3()
    sea = evaluate_sku_v3(_sku1001(on_hand_qty=62), policy, D0)
    assert sea.coverage_days == 31.0
    assert sea.stockout_date == date(2027, 1, 27)
    assert (sea.stockout_date - D0).days == 30
    assert sea.lead_time_days == 30  # sea is feasible

    # 60 units would have 30.0 coverage ignoring promo, but Jan 3 promo demand
    # moves baseline stockout to Jan 26 (day 29), so sea would arrive too late.
    air = evaluate_sku_v3(_sku1001(on_hand_qty=60), policy, D0)
    assert air.coverage_days == 30.0
    assert air.stockout_date == date(2027, 1, 26)
    assert air.lead_time_days == 7


def test_workbench_v3_summary_and_calc_id_reflect_batch_changes():
    policy = ReplenishmentPolicyV3()
    base = evaluate_sku_v3(_sku1001(), policy, D0)
    late = evaluate_sku_v3(
        _sku1001((InboundBatch(batch_id="B-LATE", qty=40, eta_date=date(2027, 1, 20)),)),
        policy, D0,
    )
    plan_base = build_workbench_v3([base], policy, D0, warehouse_id="WH-US-01")
    plan_late = build_workbench_v3([late], policy, D0, warehouse_id="WH-US-01")
    assert plan_base["policy_version"] == "SP-2027-02-v3"
    assert plan_base["plan_calc_id"] != plan_late["plan_calc_id"]
    assert plan_base["summary"]["in_transit_warning_sku_count"] == 0
    assert plan_base["summary"]["arrival_after_stockout_count"] == 1
    assert plan_late["summary"]["in_transit_warning_sku_count"] == 1
    assert plan_late["summary"]["late_in_transit_sku_count"] == 1
    assert plan_late["summary"]["late_in_transit_qty_total"] == 40
    assert plan_base["plan_calc_id"] == build_workbench_v3([base], policy, D0, warehouse_id="WH-US-01")["plan_calc_id"]


def test_inbound_batch_validation_errors():
    policy = ReplenishmentPolicyV3()
    with pytest.raises(AppError) as err:
        evaluate_sku_v3(_sku1001((InboundBatch(batch_id="B1", qty=0, eta_date=date(2027, 1, 2)),)), policy, D0)
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError) as err:
        evaluate_sku_v3(_sku1001((
            InboundBatch(batch_id="B1", qty=1, eta_date=date(2027, 1, 2)),
            InboundBatch(batch_id="B1", qty=2, eta_date=date(2027, 1, 3)),
        )), policy, D0)
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    missing_history = SkuInputV3(
        sku_id="SKU-1001", warehouse_id="WH-US-01", supplier_id="SUP-01",
        unit_cost_cents=100, moq=10, pack_size=10, on_hand_qty=12,
        in_transit_qty=0, reserved_qty=0, sales_by_date={},
    )
    with pytest.raises(AppError) as err:
        evaluate_sku_v3(missing_history, policy, D0)
    assert err.value.code == ErrorCode.DATA_INCOMPLETE