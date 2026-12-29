# -*- coding: utf-8 -*-
"""M14-T1: SP-2027-01-v2 replenishment workbench rule unit tests."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.domain.errors import AppError, ErrorCode
from app.rules.replenishment_v2 import (
    ReplenishmentPolicyV2,
    SkuInputV2,
    evaluate_sku_v2,
    forecast_demand_v2,
)
from app.rules.supply import SupplyPolicy

D0 = date(2026, 12, 28)


def _history(qty: int = 10, days: int = 28) -> dict[date, int]:
    return {D0 - timedelta(days=i): qty for i in range(days, 0, -1)}


def _sku(**overrides) -> SkuInputV2:
    values = dict(
        sku_id="SKU-TEST",
        title="测试商品",
        warehouse_id="WH-US-01",
        supplier_id="SUP-01",
        unit_cost_cents=1200,
        moq=10,
        pack_size=10,
        on_hand_qty=12,
        in_transit_qty=0,
        reserved_qty=0,
        sales_by_date=_history(2),
        promo_flag_dates=frozenset(),
        calendar_promo_dates=frozenset(),
    )
    values.update(overrides)
    return SkuInputV2(**values)


def test_policy_inherits_shared_knobs_but_pins_v2_version():
    policy = ReplenishmentPolicyV2.from_supply_policy(SupplyPolicy())
    assert policy.version == "SP-2027-01-v2"
    assert policy.horizon_days == 14 and policy.lookback_days == 28
    assert policy.sea_days == 30 and policy.air_days == 7
    assert policy.plan_budget_cents == 300000
    assert policy.z_score == Decimal("1.65")
    assert policy.projection_days == 37


def test_clean_history_excludes_suspected_stockout_and_historical_promo_days():
    policy = ReplenishmentPolicyV2()
    sales = _history(10)
    zero_day = D0 - timedelta(days=3)
    promo_day = D0 - timedelta(days=5)
    sales[zero_day] = 0
    sales[promo_day] = 30

    fc = forecast_demand_v2(
        sales, {promo_day}, set(), D0, policy,
    )
    assert fc.excluded_stockout_days == 1
    assert fc.excluded_promo_days == 1
    assert fc.valid_days == 26
    assert fc.d1 == 10 and fc.base_daily == 10
    assert fc.raw_base_daily > fc.base_daily
    assert fc.demand_sigma == 0
    assert fc.promo_uplift_source == "policy_fallback"
    assert fc.promo_uplift_bps == 2500
    assert fc.forecast_14d == 140
    assert fc.cleaning_fallback is False


def test_historical_promo_uplift_is_used_when_enough_samples_exist():
    policy = ReplenishmentPolicyV2()
    sales = _history(10)
    promo_days = {D0 - timedelta(days=2), D0 - timedelta(days=9), D0 - timedelta(days=16)}
    for day in promo_days:
        sales[day] = 20
    future = {D0, D0 + timedelta(days=3), D0 + timedelta(days=14)}

    fc = forecast_demand_v2(sales, promo_days, future, D0, policy)
    assert fc.excluded_promo_days == 3
    assert fc.base_daily == 10
    assert fc.promo_uplift_source == "historical"
    assert fc.promo_uplift_bps == 10000
    # Only D0..D0+13 count toward the 14-day forecast; D0+14 is projection-only.
    assert fc.promo_days == 2
    assert fc.promo_dates == (D0, D0 + timedelta(days=3))
    assert fc.promo_extra_qty == 20
    assert fc.forecast_14d == 160


def test_zero_sales_sku_is_slow_moving_not_a_stockout_heuristic_victim():
    policy = ReplenishmentPolicyV2()
    fc = forecast_demand_v2(_history(0), set(), set(), D0, policy)
    assert fc.valid_days == 28
    assert fc.excluded_stockout_days == 0
    assert fc.base_daily == 0

    result = evaluate_sku_v2(_sku(sales_by_date=_history(0), on_hand_qty=20), policy, D0).to_dict()
    assert result["classification"] == "SLOW_MOVING"
    assert result["suggested_qty"] == 0
    assert result["coverage_days"] is None
    assert result["safety_stock"] == 0
    assert result["stockout_date"] is None
    assert result["latest_order_date"] is None


def test_statistical_safety_stock_uses_lead_time_sigma_and_transport_mode():
    policy = ReplenishmentPolicyV2()
    air = evaluate_sku_v2(_sku(on_hand_qty=12), policy, D0).to_dict()
    # constant d=2, air sigma=5, Z=1.65 -> ceil(1.65 * 2 * 5) = 17
    assert air["transport"] == "air"
    assert air["lead_time_days"] == 7
    assert air["safety_stock"] == 17

    sea = evaluate_sku_v2(_sku(on_hand_qty=60), policy, D0).to_dict()
    # coverage=30 -> not < sea_days(30) -> sea; Z * d * sigma_L(10) = 33
    assert sea["transport"] == "sea"
    assert sea["lead_time_days"] == 30
    assert sea["safety_stock"] == 33
    assert sea["suggested_qty"] == 10

    # Higher demand variability increases safety stock for the same mode.
    varied_sales = dict(_history(2))
    for offset in range(1, 5):
        varied_sales[D0 - timedelta(days=offset)] = 8
    varied = evaluate_sku_v2(_sku(on_hand_qty=12, sales_by_date=varied_sales), policy, D0).to_dict()
    assert varied["demand_sigma"] > 1
    assert varied["transport"] == "air"
    assert varied["safety_stock"] > air["safety_stock"]


def test_projection_gives_stockout_latest_order_and_plan_arrival_dates():
    policy = ReplenishmentPolicyV2()
    result = evaluate_sku_v2(_sku(on_hand_qty=12), policy, D0).to_dict()
    assert result["classification"] == "STOCKOUT_RISK"
    assert result["forecast_14d"] == 28
    assert result["safety_stock"] == 17
    assert result["target_qty"] == 45
    assert result["gap_qty"] == 33
    assert result["suggested_qty"] == 40
    assert result["arrival_date"] == "2027-01-04"
    assert result["stockout_date"] == "2027-01-03"
    assert result["latest_order_date"] == "2026-12-27"
    assert result["order_urgent"] is True
    assert result["stockout_after_plan_date"] == "2027-01-03"
    points = result["projection"]
    assert len(points) == 37
    assert points[5]["baseline_qty"] == 0.0
    assert points[6]["baseline_qty"] == -2.0 and points[6]["date"] == "2027-01-03"
    assert points[7]["arrival_qty"] == 40 and points[7]["planned_qty"] == 36.0


def test_promo_stock_uses_future_promo_dates_and_orders_before_deadline():
    policy = ReplenishmentPolicyV2()
    promo = D0 + timedelta(days=6)  # 2027-01-03
    result = evaluate_sku_v2(
        _sku(on_hand_qty=38, calendar_promo_dates={promo}), policy, D0,
    ).to_dict()
    assert result["promo_days"] == 1
    assert result["promo_dates"] == ["2027-01-03"]
    assert result["promo_uplift_source"] == "policy_fallback"
    assert result["promo_uplift_pct"] == 25.0
    assert result["forecast_14d"] == 29
    assert result["safety_stock"] == 17
    assert result["gap_qty"] == 8
    assert result["classification"] == "PROMO_STOCK"
    assert result["suggested_qty"] == 10
    assert result["transport"] == "air"
    assert result["latest_order_date"] == "2027-01-08"
    assert result["order_urgent"] is False
    promo_point = next(p for p in result["projection"] if p["date"] == "2027-01-03")
    assert promo_point["promo"] is True and promo_point["demand_qty"] == 2.5


def test_missing_history_is_still_data_incomplete():
    policy = ReplenishmentPolicyV2()
    sales = _history(2)
    del sales[D0 - timedelta(days=4)]
    with pytest.raises(AppError) as err:
        forecast_demand_v2(sales, set(), set(), D0, policy)
    assert err.value.code == ErrorCode.DATA_INCOMPLETE
