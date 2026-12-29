# -*- coding: utf-8 -*-
"""UAT-16: refund contribution recalculation and finance-confirmed cost reversal."""
from __future__ import annotations

from decimal import Decimal

from app.rules.contribution import recalc_contribution_after_refund


def test_refund_19_90_then_finance_cost_reversal_5_00():
    first = recalc_contribution_after_refund("19.23", "19.90")
    assert first["contribution"] == Decimal("-0.67")
    assert first["cost_reversal_applied"] is False and first["cost_reversed"] == Decimal("0.00")

    confirmed = recalc_contribution_after_refund(
        "19.23", "19.90", return_status="RETURNED", finance_cost_reversal="5.00", finance_confirmed=True,
    )
    assert confirmed["contribution"] == Decimal("4.33")
    assert confirmed["cost_reversal_applied"] is True and confirmed["cost_reversed"] == Decimal("5.00")


def test_return_status_alone_does_not_reverse_cost():
    res = recalc_contribution_after_refund("19.23", "19.90", return_status="RETURNED")
    assert res["contribution"] == Decimal("-0.67") and res["cost_reversed"] == Decimal("0.00")
    unconfirmed = recalc_contribution_after_refund(
        "19.23", "19.90", return_status="RETURNED", finance_cost_reversal="5.00", finance_confirmed=False,
    )
    assert unconfirmed["contribution"] == Decimal("-0.67") and unconfirmed["cost_reversal_applied"] is False