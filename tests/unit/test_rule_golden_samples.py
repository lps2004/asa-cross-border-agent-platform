# -*- coding: utf-8 -*-
"""M0 rule golden samples: arithmetic checks only (rule engine arrives M2/M6)."""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDENS = ROOT / "evals" / "rule_golden_samples.json"


def _ceil_frac(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def _load() -> dict[str, dict]:
    doc = json.loads(GOLDENS.read_text(encoding="utf-8"))
    assert doc["version"] == "v0.3-m0"
    return {s["id"]: s for s in doc["samples"]}


def test_rule_golden_file_has_five_samples():
    samples = _load()
    assert list(samples) == ["RG-01", "RG-02", "RG-03", "RG-04", "RG-05"]
    assert samples["RG-01"]["uat_ref"] == "UAT-11"
    assert samples["RG-03"]["uat_ref"] == "UAT-15"
    assert samples["RG-04"]["uat_ref"] == "UAT-16"


def test_rg01_replenishment_suggested_qty():
    s = _load()["RG-01"]
    i, e = s["inputs"], s["expected"]
    gap = i["demand"] + i["safety_stock"] - i["available_qty"] - i["inbound_in_window"]
    pack = i["pack_size"]
    rounded_gap = _ceil_frac(Fraction(gap, pack)) * pack
    moq_qty = _ceil_frac(Fraction(i["moq"], pack)) * pack
    suggested = max(rounded_gap, moq_qty)
    assert gap == e["gap"] == 15
    assert rounded_gap == e["rounded_gap"] == 20
    assert moq_qty == e["moq_qty"] == 10
    assert suggested == e["suggested_qty"] == 20
    # No negative daily balance after the plan: 55 + 20 + 20 - 70 - 20 = 5 >= 0
    assert i["available_qty"] + i["inbound_in_window"] + suggested - i["demand"] - i["safety_stock"] >= 0


def test_rg02_cumulative_difference_rounding():
    s = _load()["RG-02"]
    i, e = s["inputs"], s["expected"]
    daily = Fraction(i["daily_demand"])
    demand = _ceil_frac(daily * i["days"])
    target = demand + i["safety_stock"]
    balance = i["available_qty"] + i["inbound_in_window"] + i["suggested_qty"] - demand
    assert demand == e["demand_7d"] == 71
    assert target == e["target_qty"] == 91
    assert balance == e["balance_after_plan"] == 24


def test_rg03_contribution_decimal_exact():
    s = _load()["RG-03"]
    i, e = s["inputs"], s["expected"]
    contribution = (
        Decimal(i["revenue_usd"]) - Decimal(i["refund_usd"])
        - Decimal(i["cost_usd"]) - Decimal(i["ad_spend_usd"])
    )
    assert contribution == Decimal(e["contribution_usd"]) == Decimal("19.23")


def test_rg04_refund_and_cost_reversal():
    s = _load()["RG-04"]
    i, e = s["inputs"], s["expected"]
    after_refund = Decimal("-0.67")  # UAT-16 baseline after 19.90 refund
    after_reversal = after_refund + Decimal(i["cost_reversal_usd"])
    assert after_refund == Decimal(e["contribution_after_refund_usd"])
    assert after_reversal == Decimal(e["contribution_after_cost_reversal_usd"]) == Decimal("4.33")


def test_rg05_half_up_formula():
    s = _load()["RG-05"]
    i, e = s["inputs"], s["expected"]
    # half_up(a/b) = (2a + b) // (2b)
    assert (2 * i["a"] + i["b"]) // (2 * i["b"]) == e["result"] == 17
    assert (Decimal(i["a"]) / Decimal(i["b"])).quantize(Decimal("1"), rounding=ROUND_HALF_UP) == Decimal(17)