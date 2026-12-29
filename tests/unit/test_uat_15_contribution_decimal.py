# -*- coding: utf-8 -*-
"""UAT-15: contribution Decimal arithmetic, fee completeness, duplicate bills."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.errors import AppError, ErrorCode
from app.rules.contribution import (
    compute_line_contribution,
    compute_sku_contribution,
    dedupe_bills,
)


def test_contribution_exact_decimal():
    assert compute_line_contribution({
        "revenue": "43.80", "platform_fee": "6.57", "ad_spend": "8.00", "logistics_cost": "10.00",
    }) == Decimal("19.23")
    assert compute_line_contribution({
        "sales_amount": 43.80, "commission": "6.57", "advertising": "8.00", "fulfillment_cost": "10.00",
    }) == Decimal("19.23")


def test_missing_any_fee_is_incomplete_not_zeroed():
    with pytest.raises(AppError) as err:
        compute_line_contribution({"revenue": "43.80", "platform_fee": "6.57", "ad_spend": "8.00"})
    assert err.value.code == ErrorCode.DATA_INCOMPLETE
    res = compute_sku_contribution([{"sku_id": "SKU-1", "revenue": "43.80", "platform_fee": "6.57"}])
    assert res["status"] == "BLOCKED" and res["error_code"] == "DATA_INCOMPLETE"
    assert "ad_spend" in res["missing"]["SKU-1"] and "logistics_cost" in res["missing"]["SKU-1"]


def test_duplicate_bill_not_doubled_and_missing_fee_blocks_sku_report():
    bills = [
        {"bill_id": "B1", "sku_id": "SKU-1", "fee_type": "platform_fee", "amount": "6.57"},
        {"bill_id": "B1", "sku_id": "SKU-1", "fee_type": "platform_fee", "amount": "6.57"},
        {"bill_id": "B2", "sku_id": "SKU-1", "fee_type": "ad_spend", "amount": "8.00"},
        {"bill_id": "B3", "sku_id": "SKU-1", "fee_type": "logistics_cost", "amount": "10.00"},
    ]
    assert len(dedupe_bills(bills)) == 3
    ok = compute_sku_contribution([{"sku_id": "SKU-1", "revenue": "43.80"}], bills=bills)
    assert ok["status"] == "OK" and ok["rows"][0]["contribution"] == Decimal("19.23")

    incomplete = compute_sku_contribution(
        [{"sku_id": "SKU-1", "revenue": "43.80"}],
        bills=bills[:3],  # missing logistics_cost
    )
    assert incomplete["status"] == "BLOCKED" and incomplete["error_code"] == "DATA_INCOMPLETE"
    assert incomplete["missing"]["SKU-1"] == ["logistics_cost"]