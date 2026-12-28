# -*- coding: utf-8 -*-
"""M2 integration: DB-backed SupplyService / TradeService against seeded test schemas."""
from __future__ import annotations

from datetime import datetime

import pytest

from app.domain.errors import AppError, ErrorCode
from scripts import _env
from services.supply.service import SupplyService
from services.trade.service import TradeService


@pytest.fixture(scope="module")
def supply_service():
    return SupplyService(database=_env.schema_topology()["supply"]["test_name"])


@pytest.fixture(scope="module")
def trade_service():
    return TradeService(database=_env.schema_topology()["trade"]["test_name"])


def test_supply_snapshot_hash_items_and_scope_not_found(supply_service):
    snap = supply_service.get_snapshot("WH-US-01")
    assert snap["snapshot_version"] == 1
    assert snap["as_of"].startswith("2026-12-28T12:00:00")
    assert snap["policy_version"] == "SP-2026-12-v1"
    assert len(snap["items"]) == 8
    by_sku = {i["sku_id"]: i for i in snap["items"]}
    assert by_sku["SKU-1001"]["on_hand_qty"] == 12
    assert by_sku["SKU-1001"]["available_qty"] == 12
    assert "inventory:SKU-1001:on_hand_qty" in snap["citations"]
    assert "supply_policy:SP-2026-12-v1:plan_budget_cents" in snap["citations"]
    with pytest.raises(AppError) as err:
        supply_service.get_snapshot("WH-XX-99")
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND
    with pytest.raises(AppError) as err:
        supply_service.get_snapshot("WH-US-01", sku_ids=["SKU-1002"])
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_supply_forecast_uses_28_day_history_and_promo_calendar(supply_service):
    fc = supply_service.forecast_demand("WH-US-01", "SKU-1001")
    assert fc["base_daily"] == "2.00"
    assert fc["promo_days"] == 1
    assert fc["forecast_14d"] == 29
    assert fc["safety_stock"] == 10
    assert fc["citations"] == [
        "forecast:SKU-1001:forecast_14d",
        "supply_policy:SP-2026-12-v1:lead_time_days",
    ]
    fc_other = supply_service.forecast_demand("WH-US-01", "SKU-1003")
    assert fc_other["promo_days"] == 0 and fc_other["forecast_14d"] == 28


def test_supply_plan_matches_seed_distribution_and_budget(supply_service):
    plan = supply_service.plan_replenishment("WH-US-01")
    assert len(plan["lines"]) == 8
    # WH-US-01 holds odd SKUs 1001..1015: 6 suggestions, 134000 cents.
    assert len(plan["suggestions"]) == 6
    assert plan["total_cost_cents"] == 134000
    assert plan["budget_ok"] is True
    assert plan["budget_exceeded"] is False
    assert plan["plan_calc_id"].startswith("CALC-")
    assert plan["snapshot_version"] == 1
    assert "sku:SKU-1001:classification" in plan["citations"]
    assert "supply_policy:SP-2026-12-v1:plan_budget_cents" in plan["citations"]
    # repeated call is deterministic
    assert supply_service.plan_replenishment("WH-US-01")["plan_calc_id"] == plan["plan_calc_id"]

    subset = supply_service.plan_replenishment("WH-US-01", sku_ids=["SKU-1001", "SKU-1013"])
    assert [l["sku_id"] for l in subset["lines"]] == ["SKU-1001", "SKU-1013"]
    assert len(subset["suggestions"]) == 1
    assert subset["total_cost_cents"] == 36000

    none_plan = supply_service.plan_replenishment("WH-US-01", sku_ids=["SKU-1013", "SKU-1015"])
    assert none_plan["no_replenish_needed"] is True
    assert none_plan["suggestions"] == []
    assert none_plan["error_code"] == "NO_REPLENISH_NEEDED"


def test_trade_get_order_scope_and_fields(trade_service):
    order = trade_service.get_order("SO-20261120-0011", "U-4003")
    assert order["status"] == "PAID"
    assert len(order["items"]) == 3
    assert order["address"]["city"] == "青岛"
    assert order["paid_amount_cents"] == 16253
    assert "order:SO-20261120-0011:status" in order["citations"]
    with pytest.raises(AppError) as err:
        trade_service.get_order("SO-20261120-0011", "U-4001")
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND
    with pytest.raises(AppError) as err:
        trade_service.get_order("SO-NOT-EXIST", "U-4003")
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_trade_refund_policy_and_calculation_on_seeded_paid_order(trade_service):
    items = [{"item_id": 31}, {"item_id": 32, "qty": 2}, {"item_id": 33}]
    partial = trade_service.evaluate_refund_policy(
        "SO-20261120-0011", "U-4003", "quality", [{"item_id": 31}],
    )
    assert partial["eligible"] is False
    assert partial["error_code"] == "PARTIAL_REFUND_NOT_ALLOWED"
    no_reason = trade_service.evaluate_refund_policy(
        "SO-20261120-0011", "U-4003", "no_reason", items,
    )
    assert no_reason["eligible"] is False
    assert no_reason["error_code"] == "INELIGIBLE_CATEGORY"
    decision = trade_service.evaluate_refund_policy("SO-20261120-0011", "U-4003", "quality", items)
    assert decision["eligible"] is True
    assert decision["whole_order"] is True
    assert decision["risk_tier"] == "R2"
    assert decision["requires_gate"] == "approver_decision"
    calc = trade_service.calculate_refund("SO-20261120-0011", "U-4003", "quality", items)
    assert calc["requested_total_cents"] == 16253
    assert calc["goods_refund_cents"] == 16253
    assert calc["freight_refund_cents"] == 0
    assert len(calc["lines"]) == 3
    assert calc["calc_id"].startswith("CALC-")
    assert "calc:requested_total_cents" in calc["citations"]


def test_trade_delivered_refund_window_and_half_up_alloc(trade_service):
    # as_of inside the 15-day window; default as_of (2026-12-28) is outside.
    within = "2026-11-24T12:00:00+08:00"
    decision = trade_service.evaluate_refund_policy(
        "SO-20261120-0001", "U-4001", "quality", [{"item_id": 1}], as_of=within,
    )
    assert decision["eligible"] is True
    assert decision["risk_tier"] == "R1" and decision["requires_gate"] == "user_confirm"
    expired = trade_service.evaluate_refund_policy(
        "SO-20261120-0001", "U-4001", "quality", [{"item_id": 1}],
        as_of=datetime(2026, 12, 28, 12, 0),
    )
    assert expired["eligible"] is False and expired["error_code"] == "OUT_OF_WINDOW"
    opened_no_reason = trade_service.evaluate_refund_policy(
        "SO-20261120-0001", "U-4001", "no_reason", [{"item_id": 1}], as_of=within,
    )
    assert opened_no_reason["error_code"] == "OPENED_NO_REASON"
    calc = trade_service.calculate_refund(
        "SO-20261120-0001", "U-4001", "quality", [{"item_id": 2, "qty": 1}], as_of=within,
    )
    # price 2599, discount_share 4, qty 2 -> half_up(4*1/2)=2
    assert calc["lines"][0]["discount_alloc_cents"] == 2
    assert calc["requested_total_cents"] == 2597


def test_trade_address_change_service(trade_service):
    ok = trade_service.evaluate_address_change(
        "SO-20261120-0011", "U-4003", "SD-济南-新地址1号",
    )
    assert ok["allowed"] is True
    assert ok["new_address"]["province"] == "SD"
    assert ok["new_address"]["city"] == "济南"
    assert ok["new_address"]["detail"] == "新地址1号"
    assert ok["risk_tier"] == "R1" and ok["requires_gate"] == "user_confirm"
    bad = trade_service.evaluate_address_change("SO-20261120-0011", "U-4003", "bad")
    assert bad["allowed"] is False and bad["error_code"] == "INVALID_ADDRESS"
    shipped = trade_service.evaluate_address_change(
        "SO-20261120-0007", "U-4007", "SD-济南-新地址1号",
    )
    assert shipped["allowed"] is False and shipped["error_code"] == "SHIPPED_CANNOT_CHANGE"
    with pytest.raises(AppError) as err:
        trade_service.evaluate_address_change("SO-20261120-0011", "U-4001", "SD-济南-新地址1号")
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND