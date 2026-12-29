# -*- coding: utf-8 -*-
"""Contribution margin rules (M6) — Decimal arithmetic, fee completeness and bill dedup."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Mapping

from app.domain.errors import AppError, ErrorCode
from app.rules.common import as_decimal

CENT = Decimal("0.01")
REQUIRED_FEES = ("platform_fee", "ad_spend", "logistics_cost")
FEE_ALIASES = {
    "platform_fee": "platform_fee",
    "commission": "platform_fee",
    "ad_spend": "ad_spend",
    "advertising": "ad_spend",
    "ad_cost": "ad_spend",
    "logistics_cost": "logistics_cost",
    "fulfillment_cost": "logistics_cost",
    "shipping_cost": "logistics_cost",
}
REVENUE_KEYS = ("revenue", "sales_amount", "goods_amount")


def q2(value: Any) -> Decimal:
    return as_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _line_value(mapping: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for k in keys:
        if k in mapping and mapping[k] is not None:
            return mapping[k]
    return None


def compute_line_contribution(line: Mapping[str, Any]) -> Decimal:
    revenue = _line_value(line, REVENUE_KEYS)
    missing = []
    if revenue is None:
        missing.append("revenue")
    fees: dict[str, Any] = {}
    for raw_key, value in line.items():
        canonical = FEE_ALIASES.get(str(raw_key))
        if canonical is not None:
            fees[canonical] = value
    for fee_name in REQUIRED_FEES:
        if fees.get(fee_name) is None:
            missing.append(fee_name)
    if missing:
        raise AppError(ErrorCode.DATA_INCOMPLETE, f"missing contribution fields: {','.join(sorted(missing))}")
    total = as_decimal(revenue)
    for fee_name in REQUIRED_FEES:
        total -= as_decimal(fees[fee_name])
    return q2(total)


def dedupe_bills(bills: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate bills by bill_id (or deterministic composite when absent); duplicates never double-count."""
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for bill in bills:
        bill_id = bill.get("bill_id") or bill.get("invoice_id") or bill.get("id")
        if bill_id is None:
            key = "|".join(str(bill.get(k, "")) for k in ("sku_id", "fee_type", "amount", "billed_at"))
        else:
            key = str(bill_id)
        if key in seen:
            continue
        seen.add(key)
        result.append(dict(bill))
    return result


def compute_sku_contribution(
    lines: Iterable[Mapping[str, Any]],
    bills: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute SKU contribution; use line fees, or aggregate deduplicated bills when provided."""
    line_list = list(lines)
    if not line_list:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "lines are required")
    sku_revenue: dict[str, Decimal] = {}
    sku_fees: dict[str, dict[str, Decimal]] = {}
    sku_present: dict[str, set[str]] = {}
    for line in line_list:
        sku = str(line.get("sku_id") or "")
        if not sku:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "sku_id is required")
        revenue = _line_value(line, REVENUE_KEYS)
        if revenue is None:
            return {"status": "BLOCKED", "error_code": "DATA_INCOMPLETE", "missing": ["revenue"], "sku_id": sku}
        sku_revenue[sku] = sku_revenue.get(sku, Decimal("0")) + as_decimal(revenue)
        fees = sku_fees.setdefault(sku, {name: Decimal("0") for name in REQUIRED_FEES})
        present = sku_present.setdefault(sku, set())
        for raw_key, value in line.items():
            canonical = FEE_ALIASES.get(str(raw_key))
            if canonical is not None and value is not None:
                fees[canonical] += as_decimal(value)
                present.add(canonical)

    if bills is not None:
        # Bill aggregation replaces line-level fee details; missing fee types block the SKU report.
        bill_fees: dict[str, dict[str, Decimal]] = {}
        for bill in dedupe_bills(bills):
            sku = str(bill.get("sku_id") or "")
            if not sku:
                continue
            fee_type = FEE_ALIASES.get(str(bill.get("fee_type") or "").lower())
            if fee_type is None:
                continue
            bill_fees.setdefault(sku, {name: Decimal("0") for name in REQUIRED_FEES})
            bill_fees[sku][fee_type] += as_decimal(bill.get("amount") or "0")
        sku_fees = {}
        for sku in sku_revenue:
            if sku not in bill_fees:
                return {
                    "status": "BLOCKED", "error_code": "DATA_INCOMPLETE",
                    "reason": "MISSING_LINE_FEES", "missing_sku": sku,
                }
            sku_fees[sku] = bill_fees[sku]

    rows: list[dict[str, Any]] = []
    missing_fields: dict[str, list[str]] = {}
    for sku, revenue in sorted(sku_revenue.items()):
        if sku not in sku_fees:
            missing_fields[sku] = list(REQUIRED_FEES)
            continue
        # Bill mode replaces line fees; otherwise every required fee must be present on input lines.
        if bills is not None:
            present = {
                FEE_ALIASES[str(b.get("fee_type") or "").lower()]
                for b in dedupe_bills(bills)
                if str(b.get("sku_id") or "") == sku
                and str(b.get("fee_type") or "").lower() in FEE_ALIASES
            }
        else:
            present = sku_present.get(sku, set())
        missing = [f for f in REQUIRED_FEES if f not in present]
        if missing:
            missing_fields[sku] = missing
            continue
        fees = sku_fees[sku]
        contribution = q2(revenue - sum(fees.values(), Decimal("0")))
        rows.append({
            "sku_id": sku,
            "revenue": q2(revenue),
            "fees": {k: q2(v) for k, v in fees.items()},
            "contribution": contribution,
            "currency": "USD",
        })
    if missing_fields:
        return {
            "status": "BLOCKED", "error_code": "DATA_INCOMPLETE",
            "reason": "MISSING_LINE_FEES", "missing": missing_fields,
            "rows": rows,
        }
    return {
        "status": "OK",
        "currency": "USD",
        "rows": rows,
        "total_contribution": q2(sum((r["contribution"] for r in rows), Decimal("0"))),
    }


def recalc_contribution_after_refund(
    original_contribution: Any,
    refund_amount: Any,
    *,
    return_status: str | None = None,
    finance_cost_reversal: Any = None,
    finance_confirmed: bool | None = None,
) -> dict[str, Any]:
    """Subtract refund; only a finance-confirmed cost reversal adds cost back (status alone never does)."""
    base = as_decimal(original_contribution)
    refund = as_decimal(refund_amount)
    after_refund = q2(base - refund)
    reversal = Decimal("0")
    applied = False
    if finance_cost_reversal is not None:
        if finance_confirmed is False:
            applied = False
        else:
            reversal = as_decimal(finance_cost_reversal)
            after_refund = q2(after_refund + reversal)
            applied = True
    return {
        "status": "OK",
        "currency": "USD",
        "original_contribution": q2(base),
        "refund_amount": q2(refund),
        "return_status": return_status,
        "cost_reversal_applied": applied,
        "cost_reversed": q2(reversal),
        "contribution": after_refund,
    }