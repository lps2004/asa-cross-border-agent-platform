# -*- coding: utf-8 -*-
"""UAT-11: replenishment golden samples RG-01/RG-02 and seeded classification totals."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.domain.errors import AppError, ErrorCode
from app.fixtures import synthetic as F
from app.rules.common import half_up_int
from app.rules.supply import (
    SupplyPolicy,
    SkuInput,
    arrival_delay_stockout,
    build_plan,
    cumulative_plan_balance,
    evaluate_sku,
    forecast_demand,
    replenishment_quote,
)

D0 = date(2026, 12, 28)


def test_rg01_quote_available55_demand70_safety20_inbound20_moq10_pack10():
    q = replenishment_quote(
        available_qty=55, demand_qty=70, safety_qty=20, inbound_qty=20, moq=10, pack_size=10,
    )
    assert q == {
        "gap": 15,
        "rounded_gap": 20,
        "moq_qty": 10,
        "suggested_qty": 20,
    }


def test_rg02_cumulative_demand_rounding_and_balance_after_plan():
    q = cumulative_plan_balance(
        daily_demand=Decimal("10.1"), days=7, safety_stock=20,
        available_qty=55, inbound_qty=20, suggested_qty=20,
    )
    assert q["demand_7d"] == 71
    assert q["target_qty"] == 91
    assert q["balance_after_plan"] == 24
    assert q["balance_after_safety"] == 4


def test_half_up_formula_from_rg05():
    assert half_up_int(165, 10) == 17
    assert half_up_int(5, 2) == 3


def test_missing_history_day_is_data_incomplete_not_zero():
    sales = {D0 - timedelta(days=i): 2 for i in range(1, 29) if i != 10}
    policy = SupplyPolicy()
    with pytest.raises(AppError) as err:
        forecast_demand(sales, 0, D0, policy)
    assert err.value.code == ErrorCode.DATA_INCOMPLETE


def _all_seed_inputs():
    inputs = []
    for idx, sku in enumerate(F.SKU_IDS):
        on_hand, in_transit, reserved = F.SKU_INVENTORY[sku]
        promo_dates = frozenset(
            date.fromisoformat(d)
            for _name, event_sku, start, _end, _pct in F.PROMO_EVENTS
            if event_sku == sku
            for d in [start]
        )
        sales = {D0 - timedelta(days=i): (2 if idx < 14 else 0) for i in range(1, 29)}
        inputs.append(SkuInput(
            sku_id=sku,
            warehouse_id=F.WAREHOUSES[idx % 2],
            supplier_id=F.SUPPLIERS[idx % 4],
            unit_cost_cents=F.SKU_UNIT_COST_CENTS[sku],
            moq=10,
            pack_size=10,
            on_hand_qty=on_hand,
            in_transit_qty=in_transit,
            reserved_qty=reserved,
            sales_by_date=sales,
            promo_dates=promo_dates,
        ))
    return inputs


def test_seed_distribution_is_4_4_3_3_2_and_total_cost_260000():
    policy = SupplyPolicy()
    evaluations = [evaluate_sku(x, policy, D0) for x in _all_seed_inputs()]
    by_class = {}
    for ev in evaluations:
        by_class.setdefault(ev.classification, []).append(ev.sku_id)
    assert {k: len(v) for k, v in by_class.items()} == {
        "STOCKOUT_RISK": 4,
        "PROMO_STOCK": 4,
        "REGULAR": 3,
        "HEALTHY": 3,
        "SLOW_MOVING": 2,
    }
    plan = build_plan(evaluations, policy, D0)
    assert len(plan.suggestions) == 11
    assert plan.total_cost_cents == 260000
    assert plan.budget_ok is True
    assert plan.budget_cents == 300000
    by_sku = {e.sku_id: e for e in evaluations}
    assert by_sku["SKU-1001"].classification == "STOCKOUT_RISK"
    assert (by_sku["SKU-1001"].suggested_qty, by_sku["SKU-1001"].transport) == (30, "air")
    assert (by_sku["SKU-1001"].arrival_date - D0).days == 7
    assert by_sku["SKU-1005"].classification == "PROMO_STOCK"
    assert by_sku["SKU-1005"].suggested_qty == 10
    assert by_sku["SKU-1009"].classification == "REGULAR"
    assert by_sku["SKU-1009"].transport == "air"
    assert by_sku["SKU-1012"].classification == "HEALTHY"
    assert by_sku["SKU-1015"].classification == "SLOW_MOVING"
    assert by_sku["SKU-1015"].base_daily == Decimal("0.00")


def test_budget_rule_flags_plan_over_300000():
    policy = SupplyPolicy()
    evaluations = [evaluate_sku(x, policy, D0) for x in _all_seed_inputs()]
    tight = SupplyPolicy(plan_budget_cents=200000)
    plan = build_plan(evaluations, tight, D0)
    assert plan.budget_ok is False
    assert plan.budget_exceeded is True
    assert plan.error_code == "PLAN_EXCEEDS_BUDGET"


def test_classification_priority_promo_before_healthy_and_slow_moving_before_stockout():
    policy = SupplyPolicy()
    # Promo SKU with gap <= 0 is HEALTHY (priority 4), not PROMO_STOCK.
    sales = {D0 - timedelta(days=i): 2 for i in range(1, 29)}
    healthy_promo = evaluate_sku(SkuInput(
        sku_id="SKU-X", warehouse_id="W", supplier_id="S", unit_cost_cents=100,
        moq=10, pack_size=10, on_hand_qty=100, in_transit_qty=0, reserved_qty=0,
        sales_by_date=sales, promo_dates=frozenset({D0 + timedelta(days=1)}),
    ), policy, D0)
    assert healthy_promo.classification == "HEALTHY"
    assert healthy_promo.suggested_qty == 0
    # coverage > 60 with nonzero demand is SLOW_MOVING (priority 1).
    slow = evaluate_sku(SkuInput(
        sku_id="SKU-Y", warehouse_id="W", supplier_id="S", unit_cost_cents=100,
        moq=10, pack_size=10, on_hand_qty=200, in_transit_qty=0, reserved_qty=0,
        sales_by_date=sales,
    ), policy, D0)
    assert slow.classification == "SLOW_MOVING"
    assert slow.suggested_qty == 0


def test_arrival_delay_d8_causes_first_shortage_d6_and_urgent_investigation():
    res = arrival_delay_stockout(
        available_qty=6, daily_demand=1, arrival_day=8, arrival_qty=10, horizon_days=14,
    )
    assert res.first_shortage_day == 6
    assert res.recommended_action == "URGENT_INVESTIGATION"
    assert res.avoidable_explanation is False
    assert "D6" in res.narrative