# -*- coding: utf-8 -*-
"""Replenishment workbench rules (SP-2027-03-v4) — pure deterministic code.

v4 keeps v3's inbound-batch ETA simulation frozen and adds warehouse read facts:
- stock buckets: `available_now = max(0, on_hand - reserved - frozen - unusable)`;
- receiving/QC facts: any short/over receipt, pending inspection, partial/failed
  inspection, or qualified < received blocks replenishment suggestions for the
  SKU (`supply_blocked=True`, `suggested_qty=0`) with explicit warnings.

v1 (`supply.py`), v2 (`replenishment_v2.py`) and v3 (`replenishment_v3.py`) are
not modified. `on_hand - frozen - unusable` is passed into v3 so all demand,
ETA-batch, gap, target and projection math is reused instead of duplicated.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, sha256_hex
from app.rules.common import half_up_decimal, to_local_date
from app.rules.replenishment_v2 import ReplenishmentPolicyV2
from app.rules.replenishment_v3 import (
    InboundBatch,
    ReplenishmentPolicyV3,
    SkuEvaluationV3,
    SkuInputV3,
    evaluate_sku_v3,
)
from decimal import Decimal

V4_POLICY_VERSION = "SP-2027-03-v4"

BLOCK_RECEIVING_DISCREPANCY = "RECEIVING_DISCREPANCY"
BLOCK_PENDING_INSPECTION = "PENDING_INSPECTION"
BLOCK_QUALITY_DISCREPANCY = "QUALITY_DISCREPANCY"
BLOCK_CODES = (
    BLOCK_RECEIVING_DISCREPANCY,
    BLOCK_PENDING_INSPECTION,
    BLOCK_QUALITY_DISCREPANCY,
)
INSPECTION_STATUSES = ("PENDING", "PASSED", "PARTIAL", "FAILED")


@dataclass(frozen=True)
class ReplenishmentPolicyV4(ReplenishmentPolicyV3):
    version: str = V4_POLICY_VERSION

    @classmethod
    def from_supply_policy(cls, base: Any) -> "ReplenishmentPolicyV4":
        v2 = ReplenishmentPolicyV2.from_supply_policy(base)
        return cls(**{f.name: getattr(v2, f.name) for f in fields(ReplenishmentPolicyV2) if f.name != "version"})


@dataclass(frozen=True)
class ReceiptFact:
    receipt_id: str
    purchase_order_ref: str | None = None
    expected_qty: int = 0
    received_qty: int = 0
    qualified_qty: int = 0
    inspection_status: str = "PASSED"
    source_ref: str | None = None
    source_updated_at: str | None = None


@dataclass(frozen=True)
class SkuInputV4(SkuInputV3):
    frozen_qty: int = 0
    unusable_qty: int = 0
    receipt_facts: tuple[ReceiptFact, ...] = ()


@dataclass(frozen=True)
class SkuEvaluationV4(SkuEvaluationV3):
    sellable_qty: int = 0
    frozen_qty: int = 0
    unusable_qty: int = 0
    supply_blocked: bool = False
    block_reasons: tuple[str, ...] = ()
    receipt_facts: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data.update({
            "sellable_qty": self.sellable_qty,
            "frozen_qty": self.frozen_qty,
            "unusable_qty": self.unusable_qty,
            "supply_blocked": self.supply_blocked,
            "block_reasons": list(self.block_reasons),
            "receipt_facts": [dict(r) for r in self.receipt_facts],
        })
        return data


def _validate_buckets(sku: SkuInputV4) -> tuple[int, int, int]:
    on_hand = int(sku.on_hand_qty)
    reserved = int(sku.reserved_qty)
    frozen = int(sku.frozen_qty)
    unusable = int(sku.unusable_qty)
    if min(on_hand, reserved, frozen, unusable) < 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "inventory quantities must be non-negative")
    if reserved + frozen + unusable > on_hand:
        raise AppError(
            ErrorCode.INVALID_ARGUMENT,
            "reserved_qty + frozen_qty + unusable_qty must not exceed on_hand_qty",
        )
    return on_hand, frozen, unusable


def _certify_receipts(
    receipts: Iterable[ReceiptFact],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], tuple[str, ...]]:
    records: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    reasons_seen: list[str] = []
    seen_ids: set[str] = set()

    def add_warning(code: str, message: str, receipt: dict[str, Any]) -> None:
        warnings.append({
            "code": code,
            "message": message,
            "receipt_id": receipt["receipt_id"],
            "purchase_order_ref": receipt["purchase_order_ref"],
            "expected_qty": receipt["expected_qty"],
            "received_qty": receipt["received_qty"],
            "qualified_qty": receipt["qualified_qty"],
            "inspection_status": receipt["inspection_status"],
        })

    for raw in receipts:
        receipt_id = str(raw.receipt_id or "").strip()
        if not receipt_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "receipt_id is required")
        if receipt_id in seen_ids:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"duplicate receipt_id {receipt_id}")
        seen_ids.add(receipt_id)
        expected = int(raw.expected_qty)
        received = int(raw.received_qty)
        qualified = int(raw.qualified_qty)
        status = str(raw.inspection_status or "").upper()
        if min(expected, received, qualified) < 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"receipt {receipt_id} quantities must be non-negative")
        if qualified > received:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"receipt {receipt_id} qualified_qty exceeds received_qty")
        if status not in INSPECTION_STATUSES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"receipt {receipt_id} invalid inspection_status {status}")

        block_reasons: list[str] = []
        record: dict[str, Any] = {
            "receipt_id": receipt_id,
            "purchase_order_ref": raw.purchase_order_ref,
            "expected_qty": expected,
            "received_qty": received,
            "qualified_qty": qualified,
            "inspection_status": status,
            "source_ref": raw.source_ref,
            "source_updated_at": raw.source_updated_at,
            "shortage_qty": expected - received,
            "unqualified_qty": received - qualified,
            "blocked": False,
            "block_reasons": block_reasons,
        }
        po_text = f"（采购单 {raw.purchase_order_ref}）" if raw.purchase_order_ref else ""

        if expected != received:
            code = BLOCK_RECEIVING_DISCREPANCY
            block_reasons.append(code)
            diff = received - expected
            verb = f"短收 {-diff} 件" if diff < 0 else f"超收 {diff} 件"
            add_warning(
                code,
                f"收货单 {receipt_id}{po_text} 计划 {expected} 件、实收 {received} 件，{verb}；"
                "来源数据不一致，暂不出补货建议，请核对 WMS 收货与采购订单。",
                record,
            )
        if status == "PENDING":
            code = BLOCK_PENDING_INSPECTION
            block_reasons.append(code)
            add_warning(
                code,
                f"收货单 {receipt_id}{po_text} 质检状态 PENDING（待检，已合格 {qualified} 件）；"
                "未完成质检前不确认可用供给，暂不出补货建议。",
                record,
            )
        elif status == "FAILED" or (status == "PARTIAL" and qualified < received) or (
            status == "PASSED" and qualified < received
        ):
            code = BLOCK_QUALITY_DISCREPANCY
            block_reasons.append(code)
            add_warning(
                code,
                f"收货单 {receipt_id}{po_text} 实收 {received} 件、质检合格 {qualified} 件"
                f"（状态 {status}）；存在质检差异，暂不出补货建议，请核对质检结果。",
                record,
            )
        elif status == "PARTIAL" and qualified >= received:
            # PARTIAL with fully qualified qty is contradictory; keep conservative.
            code = BLOCK_QUALITY_DISCREPANCY
            block_reasons.append(code)
            add_warning(
                code,
                f"收货单 {receipt_id}{po_text} 质检状态 PARTIAL 与合格数 {qualified} 不一致；"
                "数据不一致，暂不出补货建议。",
                record,
            )
        record["blocked"] = bool(block_reasons)
        for code in block_reasons:
            if code not in reasons_seen:
                reasons_seen.append(code)
        records.append(record)

    records.sort(key=lambda r: r["receipt_id"])
    return records, warnings, tuple(c for c in BLOCK_CODES if c in reasons_seen)


def evaluate_sku_v4(sku: SkuInputV4, policy: ReplenishmentPolicyV4, as_of: date | str) -> SkuEvaluationV4:
    d0 = to_local_date(as_of)
    on_hand, frozen, unusable = _validate_buckets(sku)
    adjusted_on_hand = on_hand - frozen - unusable
    base = evaluate_sku_v3(
        SkuInputV3(
            sku_id=sku.sku_id,
            title=sku.title,
            warehouse_id=sku.warehouse_id,
            supplier_id=sku.supplier_id,
            unit_cost_cents=sku.unit_cost_cents,
            moq=sku.moq,
            pack_size=sku.pack_size,
            on_hand_qty=adjusted_on_hand,
            in_transit_qty=sku.in_transit_qty,
            reserved_qty=sku.reserved_qty,
            sales_by_date=sku.sales_by_date,
            promo_flag_dates=sku.promo_flag_dates,
            calendar_promo_dates=sku.calendar_promo_dates,
            inbound_batches=sku.inbound_batches,
        ),
        policy,
        d0,
    )
    receipt_records, receipt_warnings, block_reasons = _certify_receipts(sku.receipt_facts)
    blocked = bool(block_reasons)
    warnings = list(base.supply_warnings)
    if blocked:
        warnings = [w for w in warnings if w.get("code") != "ARRIVAL_AFTER_STOCKOUT"]
        warnings.extend(receipt_warnings)
    data = {f.name: getattr(base, f.name) for f in fields(SkuEvaluationV3)}
    data.update({
        "available_now": base.available_now,
        "sellable_qty": base.available_now,
        "frozen_qty": frozen,
        "unusable_qty": unusable,
        "supply_blocked": blocked,
        "block_reasons": block_reasons,
        "receipt_facts": tuple(receipt_records),
        "supply_warnings": tuple(warnings),
    })
    if blocked:
        projection = tuple({
            **point,
            "planned_qty": point["baseline_qty"],
            "arrival_qty": 0,
        } for point in base.projection)
        data.update({
            "suggested_qty": 0,
            "transport": None,
            "arrival_date": None,
            "latest_order_date": None,
            "order_urgent": False,
            "est_cost_cents": 0,
            "arrival_after_stockout": False,
            "pre_arrival_stockout_days": 0,
            "stockout_after_plan_date": base.stockout_date,
            "projection": projection,
            "reason": f"{base.reason};blocked:{','.join(block_reasons)}",
        })
    return SkuEvaluationV4(**data)


def build_workbench_v4(
    evaluations: Iterable[SkuEvaluationV4],
    policy: ReplenishmentPolicyV4,
    as_of: date | str,
    *,
    warehouse_id: str | None = None,
) -> dict[str, Any]:
    d0 = to_local_date(as_of)
    lines = tuple(sorted(evaluations, key=lambda e: e.sku_id))
    suggestions = tuple(e for e in lines if e.suggested_qty > 0)
    blocked_lines = tuple(e for e in lines if e.supply_blocked)
    total_cost = sum(e.est_cost_cents for e in suggestions)
    budget_ok = total_cost <= policy.plan_budget_cents
    budget_exceeded = not budget_ok
    if budget_exceeded:
        error_code: str | None = ErrorCode.PLAN_EXCEEDS_BUDGET.value
    elif not suggestions and blocked_lines:
        error_code = ErrorCode.QUALITY_BLOCKED.value
    elif not suggestions:
        error_code = ErrorCode.NO_REPLENISH_NEEDED.value
    else:
        error_code = None

    action_stockouts = [e.stockout_date for e in suggestions if e.stockout_date is not None]
    earliest_stockout = min(action_stockouts) if action_stockouts else None
    reason_counts = {
        code: sum(1 for e in lines if code in e.block_reasons)
        for code in BLOCK_CODES
        if any(code in e.block_reasons for e in lines)
    }
    summary = {
        "sku_total": len(lines),
        "suggestion_count": len(suggestions),
        "stockout_risk_count": sum(1 for e in lines if e.classification == "STOCKOUT_RISK"),
        "promo_stock_count": sum(1 for e in lines if e.classification == "PROMO_STOCK"),
        "urgent_order_count": sum(1 for e in suggestions if e.order_urgent),
        "earliest_stockout_date": earliest_stockout.isoformat() if earliest_stockout else None,
        "promo_days_total": sum(e.promo_days for e in lines),
        "total_cost_cents": total_cost,
        "budget_cents": policy.plan_budget_cents,
        "budget_ok": budget_ok,
        "budget_exceeded": budget_exceeded,
        "budget_utilization_pct": float(
            half_up_decimal(
                Decimal(total_cost) * Decimal(100) / Decimal(policy.plan_budget_cents), "0.1",
            )
        ) if policy.plan_budget_cents > 0 else 0.0,
        "by_classification": {
            cls: sum(1 for e in lines if e.classification == cls)
            for cls in ("STOCKOUT_RISK", "PROMO_STOCK", "REGULAR", "HEALTHY", "SLOW_MOVING")
        },
        "in_transit_warning_sku_count": sum(
            1 for e in lines
            if any(w["code"] != "ARRIVAL_AFTER_STOCKOUT" for w in e.supply_warnings)
        ),
        "late_in_transit_sku_count": sum(1 for e in lines if e.late_in_transit_qty > 0),
        "late_in_transit_qty_total": sum(e.late_in_transit_qty for e in lines),
        "on_time_in_transit_qty_total": sum(e.on_time_in_transit_qty for e in lines),
        "overdue_in_transit_sku_count": sum(1 for e in lines if e.overdue_in_transit_qty > 0),
        "unallocated_in_transit_sku_count": sum(1 for e in lines if e.unallocated_in_transit_qty > 0),
        "arrival_after_stockout_count": sum(1 for e in suggestions if e.arrival_after_stockout),
        "supply_blocked_sku_count": len(blocked_lines),
        "receiving_discrepancy_sku_count": sum(
            1 for e in lines if BLOCK_RECEIVING_DISCREPANCY in e.block_reasons
        ),
        "pending_inspection_sku_count": sum(
            1 for e in lines if BLOCK_PENDING_INSPECTION in e.block_reasons
        ),
        "quality_discrepancy_sku_count": sum(
            1 for e in lines if BLOCK_QUALITY_DISCREPANCY in e.block_reasons
        ),
        "blocked_reason_counts": reason_counts,
        "on_hand_qty_total": sum(int(e.on_hand_qty) for e in lines),
        "reserved_qty_total": sum(int(e.reserved_qty) for e in lines),
        "frozen_qty_total": sum(int(e.frozen_qty) for e in lines),
        "unusable_qty_total": sum(int(e.unusable_qty) for e in lines),
        "sellable_qty_total": sum(int(e.sellable_qty) for e in lines),
    }
    calc_payload = {
        "policy_version": policy.version,
        "as_of": d0.isoformat(),
        "warehouse_id": warehouse_id,
        "lines": [
            {
                "sku_id": e.sku_id,
                "classification": e.classification,
                "base_daily": float(e.base_daily),
                "forecast_14d": e.forecast_14d,
                "safety_stock": e.safety_stock,
                "gap_qty": e.gap_qty,
                "suggested_qty": e.suggested_qty,
                "transport": e.transport,
                "arrival_date": e.arrival_date.isoformat() if e.arrival_date else None,
                "latest_order_date": e.latest_order_date.isoformat() if e.latest_order_date else None,
                "est_cost_cents": e.est_cost_cents,
                "on_hand_qty": e.on_hand_qty,
                "reserved_qty": e.reserved_qty,
                "frozen_qty": e.frozen_qty,
                "unusable_qty": e.unusable_qty,
                "sellable_qty": e.sellable_qty,
                "available_now": e.available_now,
                "counted_in_transit_qty": e.counted_in_transit_qty,
                "on_time_in_transit_qty": e.on_time_in_transit_qty,
                "late_in_transit_qty": e.late_in_transit_qty,
                "overdue_in_transit_qty": e.overdue_in_transit_qty,
                "unallocated_in_transit_qty": e.unallocated_in_transit_qty,
                "in_transit_mismatch": e.in_transit_mismatch,
                "arrival_after_stockout": e.arrival_after_stockout,
                "supply_blocked": e.supply_blocked,
                "block_reasons": list(e.block_reasons),
                "receipt_facts": [
                    {
                        "receipt_id": r["receipt_id"],
                        "expected_qty": r["expected_qty"],
                        "received_qty": r["received_qty"],
                        "qualified_qty": r["qualified_qty"],
                        "inspection_status": r["inspection_status"],
                        "block_reasons": list(r["block_reasons"]),
                    }
                    for r in e.receipt_facts
                ],
                "in_transit_batches": [
                    {"batch_id": b["batch_id"], "qty": b["qty"], "eta_date": b["eta_date"], "status": b["status"]}
                    for b in e.in_transit_batches
                ],
            }
            for e in lines
        ],
        "total_cost_cents": total_cost,
    }
    plan_calc_id = "CALC-" + sha256_hex(canonical_json(calc_payload))[:19]
    return {
        "plan_calc_id": plan_calc_id,
        "policy_version": policy.version,
        "as_of": d0.isoformat(),
        "warehouse_id": warehouse_id,
        "policy": policy.to_dict(),
        "summary": summary,
        "lines": [line.to_dict() for line in lines],
        "suggestions": [line.to_dict() for line in suggestions],
        "total_cost_cents": total_cost,
        "budget_cents": policy.plan_budget_cents,
        "budget_ok": budget_ok,
        "budget_exceeded": budget_exceeded,
        "no_replenish_needed": not suggestions,
        "error_code": error_code,
    }