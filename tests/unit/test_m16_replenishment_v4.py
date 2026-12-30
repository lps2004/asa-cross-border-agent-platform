# -*- coding: utf-8 -*-
"""M16 unit tests: SP-2027-03-v4 stock buckets + receiving/QC blocking."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.domain.errors import AppError, ErrorCode
from app.fixtures import synthetic as F
from app.rules.replenishment_v3 import (
    InboundBatch,
    ReplenishmentPolicyV3,
    SkuInputV3,
    evaluate_sku_v3,
)
from app.rules.replenishment_v4 import (
    ReceiptFact,
    ReplenishmentPolicyV4,
    SkuInputV4,
    build_workbench_v4,
    evaluate_sku_v4,
)

D0 = date(2026, 12, 28)
SALES = {D0 - timedelta(days=i): 2 for i in range(1, 29)}


def _sku(
    *,
    sku_id: str = "SKU-1001",
    on_hand_qty: int = 12,
    reserved_qty: int = 0,
    frozen_qty: int = 0,
    unusable_qty: int = 0,
    in_transit_qty: int = 0,
    batches: tuple[InboundBatch, ...] = (),
    receipts: tuple[ReceiptFact, ...] = (),
) -> SkuInputV4:
    return SkuInputV4(
        sku_id=sku_id,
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
        frozen_qty=frozen_qty,
        unusable_qty=unusable_qty,
        receipt_facts=receipts,
    )


def _receipt(**overrides) -> ReceiptFact:
    values = {
        "receipt_id": "RCV-1001",
        "purchase_order_ref": "PO-2026-1201",
        "expected_qty": 10,
        "received_qty": 10,
        "qualified_qty": 10,
        "inspection_status": "PASSED",
        "source_ref": "WMS-RCV-1001",
        "source_updated_at": "2026-12-28T09:30:00.000",
    }
    values.update(overrides)
    return ReceiptFact(**values)


def _codes(e) -> set[str]:
    return {w["code"] for w in e.supply_warnings}


def test_v4_policy_and_v1_v2_v3_versions_stay_frozen():
    assert ReplenishmentPolicyV4().version == "SP-2027-03-v4"
    assert ReplenishmentPolicyV4().to_dict()["version"] == "SP-2027-03-v4"
    assert ReplenishmentPolicyV3().version == "SP-2027-02-v3"


def test_zero_buckets_zero_receipts_match_v3_numbers():
    policy3 = ReplenishmentPolicyV3()
    policy4 = ReplenishmentPolicyV4()
    common = dict(
        sku_id="SKU-1001", title="", warehouse_id="WH-US-01", supplier_id="SUP-01",
        unit_cost_cents=F.SKU_UNIT_COST_CENTS["SKU-1001"], moq=10, pack_size=10,
        on_hand_qty=12, in_transit_qty=0, reserved_qty=0, sales_by_date=SALES,
        promo_flag_dates=frozenset(), calendar_promo_dates=frozenset({date(2027, 1, 3)}),
        inbound_batches=(),
    )
    old = evaluate_sku_v3(SkuInputV3(**common), policy3, D0)
    new = evaluate_sku_v4(_sku(), policy4, D0)
    for field in (
        "available_now", "effective_supply", "forecast_14d", "safety_stock", "target_qty",
        "gap_qty", "coverage_days", "classification", "suggested_qty", "transport",
        "arrival_date", "stockout_date", "est_cost_cents",
    ):
        assert getattr(new, field) == getattr(old, field), field
    assert new.frozen_qty == 0 and new.unusable_qty == 0
    assert new.supply_blocked is False and new.block_reasons == ()
    assert new.receipt_facts == ()


def test_buckets_reduce_sellable_and_match_v3_with_adjusted_on_hand():
    policy3 = ReplenishmentPolicyV3()
    policy4 = ReplenishmentPolicyV4()
    e4 = evaluate_sku_v4(_sku(on_hand_qty=12, reserved_qty=1, frozen_qty=2, unusable_qty=1), policy4, D0)
    # sellable = max(0, 12 - 1 - 2 - 1) = 8
    assert e4.available_now == 8 and e4.sellable_qty == 8
    assert e4.frozen_qty == 2 and e4.unusable_qty == 1
    e3 = evaluate_sku_v3(SkuInputV3(
        sku_id="SKU-1001", title="", warehouse_id="WH-US-01", supplier_id="SUP-01",
        unit_cost_cents=F.SKU_UNIT_COST_CENTS["SKU-1001"], moq=10, pack_size=10,
        on_hand_qty=9, in_transit_qty=0, reserved_qty=1, sales_by_date=SALES,
        promo_flag_dates=frozenset(), calendar_promo_dates=frozenset({date(2027, 1, 3)}),
        inbound_batches=(),
    ), policy3, D0)
    assert e4.suggested_qty == e3.suggested_qty
    assert e4.stockout_date == e3.stockout_date


def test_invalid_bucket_combination_is_rejected():
    policy = ReplenishmentPolicyV4()
    with pytest.raises(AppError) as exc:
        evaluate_sku_v4(_sku(on_hand_qty=10, reserved_qty=6, frozen_qty=3, unusable_qty=2), policy, D0)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError):
        evaluate_sku_v4(_sku(on_hand_qty=10, frozen_qty=-1), policy, D0)


def test_passed_clean_receipt_does_not_block():
    e = evaluate_sku_v4(_sku(receipts=(_receipt(),)), ReplenishmentPolicyV4(), D0)
    assert e.supply_blocked is False and e.block_reasons == ()
    assert e.suggested_qty == 40
    assert len(e.receipt_facts) == 1
    assert e.receipt_facts[0]["receipt_id"] == "RCV-1001"
    assert e.receipt_facts[0]["blocked"] is False
    assert not (_codes(e) & {"RECEIVING_DISCREPANCY", "PENDING_INSPECTION", "QUALITY_DISCREPANCY"})


def test_partial_short_receipt_blocks_suggestion_and_projection():
    e = evaluate_sku_v4(
        _sku(receipts=(_receipt(expected_qty=10, received_qty=8, qualified_qty=7,
                                inspection_status="PARTIAL"),)),
        ReplenishmentPolicyV4(), D0,
    )
    assert e.supply_blocked is True
    assert set(e.block_reasons) == {"RECEIVING_DISCREPANCY", "QUALITY_DISCREPANCY"}
    assert e.suggested_qty == 0 and e.est_cost_cents == 0 and e.transport is None
    assert e.arrival_date is None and e.latest_order_date is None and e.order_urgent is False
    assert e.arrival_after_stockout is False
    assert "ARRIVAL_AFTER_STOCKOUT" not in _codes(e)
    assert {"RECEIVING_DISCREPANCY", "QUALITY_DISCREPANCY"} <= _codes(e)
    rec = e.receipt_facts[0]
    assert rec["blocked"] is True and rec["shortage_qty"] == 2 and rec["unqualified_qty"] == 1
    assert set(rec["block_reasons"]) == {"RECEIVING_DISCREPANCY", "QUALITY_DISCREPANCY"}
    # No new order is planned while blocked: planned curve equals baseline curve.
    assert all(p["planned_qty"] == p["baseline_qty"] and p["arrival_qty"] == 0 for p in e.projection)
    assert e.stockout_after_plan_date == e.stockout_date


def test_pending_inspection_blocks_without_false_quality_claim():
    e = evaluate_sku_v4(
        _sku(receipts=(_receipt(expected_qty=10, received_qty=10, qualified_qty=0,
                                inspection_status="PENDING"),)),
        ReplenishmentPolicyV4(), D0,
    )
    assert e.supply_blocked is True
    assert set(e.block_reasons) == {"PENDING_INSPECTION"}
    assert "QUALITY_DISCREPANCY" not in _codes(e)
    assert e.suggested_qty == 0


def test_failed_inspection_blocks_as_quality_discrepancy():
    e = evaluate_sku_v4(
        _sku(receipts=(_receipt(expected_qty=10, received_qty=10, qualified_qty=0,
                                inspection_status="FAILED"),)),
        ReplenishmentPolicyV4(), D0,
    )
    assert e.supply_blocked is True and set(e.block_reasons) == {"QUALITY_DISCREPANCY"}


def test_over_receipt_blocks_receiving_discrepancy():
    e = evaluate_sku_v4(
        _sku(receipts=(_receipt(expected_qty=10, received_qty=12, qualified_qty=12),)),
        ReplenishmentPolicyV4(), D0,
    )
    assert e.supply_blocked is True and set(e.block_reasons) == {"RECEIVING_DISCREPANCY"}
    assert e.receipt_facts[0]["shortage_qty"] == -2


def test_any_bad_receipt_blocks_sku_even_with_clean_sibling_receipt():
    e = evaluate_sku_v4(
        _sku(receipts=(
            _receipt(receipt_id="RCV-OK"),
            _receipt(
                receipt_id="RCV-BAD", expected_qty=10, received_qty=9, qualified_qty=9,
                inspection_status="PARTIAL",
            ),
        )),
        ReplenishmentPolicyV4(), D0,
    )
    assert e.supply_blocked is True
    assert {r["receipt_id"]: r["blocked"] for r in e.receipt_facts} == {"RCV-OK": False, "RCV-BAD": True}


def test_build_workbench_v4_counts_blocks_and_uses_quality_blocked_error_code():
    policy = ReplenishmentPolicyV4()
    blocked = evaluate_sku_v4(_sku(unusable_qty=1, receipts=(_receipt(received_qty=8, qualified_qty=7,
                                                                    inspection_status="PARTIAL"),)), policy, D0)
    clean_sku = SkuInputV4(
        sku_id="SKU-1005", title="", warehouse_id="WH-US-01", supplier_id="SUP-01",
        unit_cost_cents=F.SKU_UNIT_COST_CENTS["SKU-1005"], moq=10, pack_size=10,
        on_hand_qty=40, in_transit_qty=0, reserved_qty=2,
        sales_by_date={D0 - timedelta(days=i): 0 for i in range(1, 29)},
        promo_flag_dates=frozenset(), calendar_promo_dates=frozenset(),
        frozen_qty=3, unusable_qty=0,
    )
    clean = evaluate_sku_v4(clean_sku, policy, D0)
    assert clean.supply_blocked is False
    wb = build_workbench_v4([blocked, clean], policy, D0, warehouse_id="WH-US-01")
    assert wb["policy_version"] == "SP-2027-03-v4"
    assert wb["summary"]["supply_blocked_sku_count"] == 1
    assert wb["summary"]["receiving_discrepancy_sku_count"] == 1
    assert wb["summary"]["pending_inspection_sku_count"] == 0
    assert wb["summary"]["quality_discrepancy_sku_count"] == 1
    assert wb["summary"]["frozen_qty_total"] == 3
    assert wb["summary"]["unusable_qty_total"] == 1
    assert wb["summary"]["blocked_reason_counts"] == {
        "RECEIVING_DISCREPANCY": 1, "QUALITY_DISCREPANCY": 1,
    }
    # clean SLOW_MOVING yields no suggestion; blocked line is excluded from suggestions.
    assert wb["suggestions"] == []
    assert wb["error_code"] == "QUALITY_BLOCKED"
    assert wb["no_replenish_needed"] is True
    line = next(x for x in wb["lines"] if x["sku_id"] == "SKU-1001")
    assert line["supply_blocked"] is True and line["frozen_qty"] == 0
    assert line["receipt_facts"][0]["receipt_id"] == "RCV-1001"


def test_build_workbench_v4_mixed_suggestions_keeps_no_error_and_calc_id_changes():
    policy = ReplenishmentPolicyV4()
    blocked = evaluate_sku_v4(_sku(unusable_qty=1, receipts=(_receipt(received_qty=8, qualified_qty=7,
                                                                    inspection_status="PARTIAL"),)), policy, D0)
    open_sku = evaluate_sku_v4(_sku(sku_id="SKU-1002"), policy, D0)
    wb = build_workbench_v4([blocked, open_sku], policy, D0, warehouse_id="WH-US-01")
    assert len(wb["suggestions"]) == 1 and wb["suggestions"][0]["sku_id"] == "SKU-1002"
    assert wb["error_code"] is None
    assert wb["summary"]["supply_blocked_sku_count"] == 1
    assert wb["plan_calc_id"].startswith("CALC-")
    # deterministic
    wb2 = build_workbench_v4([open_sku, blocked], policy, D0, warehouse_id="WH-US-01")
    assert wb["plan_calc_id"] == wb2["plan_calc_id"]