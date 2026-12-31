# -*- coding: utf-8 -*-
"""M20 procurement fulfillment rules — pure, deterministic, read-only.

Derives purchase-order arrival status, overdue/QC/quantity exceptions, supplier
scorecards and timelines from existing purchase-order, receiving and inbound
facts. No database access and no writes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Sequence

from app.infrastructure.util import format_db_iso
from app.rules.common import half_up_decimal, half_up_int, to_local_date, to_local_naive_datetime

ARRIVAL_ORDERED = "ORDERED"
ARRIVAL_PARTIAL_RECEIVED = "PARTIAL_RECEIVED"
ARRIVAL_RECEIVED = "RECEIVED"
ARRIVAL_STATUSES = (ARRIVAL_ORDERED, ARRIVAL_PARTIAL_RECEIVED, ARRIVAL_RECEIVED)

QC_PENDING_INSPECTION = "PENDING_INSPECTION"
QC_QUALITY_DISCREPANCY = "QUALITY_DISCREPANCY"
QTY_SHORT_RECEIVED = "SHORT_RECEIVED"
QTY_OVER_RECEIVED = "OVER_RECEIVED"

SCORECARD_STATUS_SCORED = "SCORED"
SCORECARD_STATUS_INSUFFICIENT_SAMPLE = "INSUFFICIENT_SAMPLE"
SCORECARD_STATUS_INSUFFICIENT_TIMING = "INSUFFICIENT_TIMING"

SCORECARD_WINDOW_DAYS = 90
SCORECARD_MIN_SAMPLE = 3


@dataclass(frozen=True)
class PurchaseOrderLine:
    line_no: int
    sku_id: str
    title: str = ""
    qty: int = 0
    unit_cost_cents: int = 0
    line_amount_cents: int = 0


@dataclass(frozen=True)
class PurchaseOrderRecord:
    po_no: str
    supplier_id: str
    warehouse_id: str
    expected_arrival_date: date | str
    created_at: datetime | date | str | None
    total_amount_cents: int
    currency: str = "USD"
    status: str = "DRAFT"
    lines: tuple[PurchaseOrderLine, ...] = ()


@dataclass(frozen=True)
class ProcurementReceiptFact:
    receipt_id: str
    sku_id: str
    purchase_order_ref: str | None
    expected_qty: int
    received_qty: int
    qualified_qty: int
    inspection_status: str
    source_ref: str | None = None
    source_updated_at: datetime | date | str | None = None


@dataclass(frozen=True)
class SupplierInfo:
    supplier_id: str
    name: str


def _normalize_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = to_local_naive_datetime(dt)
    return dt


def _normalize_date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return to_local_date(value)


def _dt_iso(value: Any) -> str | None:
    dt = _normalize_dt(value)
    return format_db_iso(dt) if dt is not None else None


def _receipt_reasons(receipt: ProcurementReceiptFact) -> tuple[list[str], list[str]]:
    qc: list[str] = []
    if receipt.inspection_status == "PENDING":
        qc.append(QC_PENDING_INSPECTION)
    elif receipt.inspection_status in {"PARTIAL", "FAILED"}:
        qc.append(QC_QUALITY_DISCREPANCY)
    elif receipt.inspection_status != "PASSED":
        qc.append(QC_QUALITY_DISCREPANCY)
    if int(receipt.qualified_qty) < int(receipt.received_qty):
        if QC_QUALITY_DISCREPANCY not in qc:
            qc.append(QC_QUALITY_DISCREPANCY)
    qty: list[str] = []
    if int(receipt.received_qty) < int(receipt.expected_qty):
        qty.append(QTY_SHORT_RECEIVED)
    elif int(receipt.received_qty) > int(receipt.expected_qty):
        qty.append(QTY_OVER_RECEIVED)
    return sorted(qc), sorted(qty)


def normalize_receipt(receipt: ProcurementReceiptFact) -> dict[str, Any]:
    qc_reasons, qty_reasons = _receipt_reasons(receipt)
    expected = int(receipt.expected_qty)
    received = int(receipt.received_qty)
    qualified = int(receipt.qualified_qty)
    return {
        "receipt_id": receipt.receipt_id,
        "sku_id": receipt.sku_id,
        "purchase_order_ref": receipt.purchase_order_ref,
        "expected_qty": expected,
        "received_qty": received,
        "qualified_qty": qualified,
        "shortage_qty": max(0, expected - received),
        "over_received_qty": max(0, received - expected),
        "unqualified_qty": max(0, received - qualified),
        "inspection_status": receipt.inspection_status,
        "source_ref": receipt.source_ref,
        "source_updated_at": _dt_iso(receipt.source_updated_at),
        "qc_exception": bool(qc_reasons),
        "qc_exception_reasons": qc_reasons,
        "has_qty_discrepancy": bool(qty_reasons),
        "qty_discrepancy_reasons": qty_reasons,
    }


def _arrival_status(ordered_qty: int, received_qty: int) -> str:
    if ordered_qty > 0 and received_qty >= ordered_qty:
        return ARRIVAL_RECEIVED
    if received_qty > 0:
        return ARRIVAL_PARTIAL_RECEIVED
    return ARRIVAL_ORDERED


def evaluate_purchase_order(
    order: PurchaseOrderRecord,
    receipts: Sequence[ProcurementReceiptFact],
    as_of_date: date | str | datetime,
) -> dict[str, Any]:
    """Evaluate one purchase order at as_of_date using linked receipt facts."""
    as_of = _normalize_date(as_of_date)
    expected = _normalize_date(order.expected_arrival_date)
    normalized = [normalize_receipt(r) for r in receipts]
    ordered_qty = sum(int(line.qty) for line in order.lines)
    received_qty = sum(r["received_qty"] for r in normalized)
    qualified_qty = sum(r["qualified_qty"] for r in normalized)
    remaining_qty = max(0, ordered_qty - received_qty)
    status = _arrival_status(ordered_qty, received_qty)
    progress_pct = 100 if ordered_qty > 0 and received_qty >= ordered_qty else (
        half_up_int(received_qty * 100, ordered_qty) if ordered_qty > 0 else 0
    )
    overdue_days = 0
    if status != ARRIVAL_RECEIVED and as_of > expected:
        overdue_days = (as_of - expected).days

    qc_reasons = sorted({reason for r in normalized for reason in r["qc_exception_reasons"]})
    qty_reasons = sorted({reason for r in normalized for reason in r["qty_discrepancy_reasons"]})

    received_by_sku: dict[str, int] = {}
    qualified_by_sku: dict[str, int] = {}
    for r in normalized:
        sku = r["sku_id"]
        received_by_sku[sku] = received_by_sku.get(sku, 0) + r["received_qty"]
        qualified_by_sku[sku] = qualified_by_sku.get(sku, 0) + r["qualified_qty"]

    line_fulfillment: list[dict[str, Any]] = []
    for line in order.lines:
        line_received = received_by_sku.get(line.sku_id, 0)
        line_qualified = qualified_by_sku.get(line.sku_id, 0)
        line_fulfillment.append({
            "line_no": int(line.line_no),
            "sku_id": line.sku_id,
            "title": line.title,
            "qty": int(line.qty),
            "unit_cost_cents": int(line.unit_cost_cents),
            "line_amount_cents": int(line.line_amount_cents),
            "received_qty": line_received,
            "qualified_qty": line_qualified,
            "remaining_qty": max(0, int(line.qty) - line_received),
            "arrival_status": _arrival_status(int(line.qty), line_received),
        })

    receipt_times = [r["source_updated_at"] for r in normalized if r["source_updated_at"]]
    latest_receipt_at = max(receipt_times) if receipt_times else None
    created_iso = _dt_iso(order.created_at)
    return {
        "po_no": order.po_no,
        "supplier_id": order.supplier_id,
        "warehouse_id": order.warehouse_id,
        "status": order.status,
        "currency": order.currency,
        "total_amount_cents": int(order.total_amount_cents),
        "expected_arrival_date": expected.isoformat(),
        "created_at": created_iso,
        "ordered_qty": ordered_qty,
        "received_qty": received_qty,
        "qualified_qty": qualified_qty,
        "remaining_qty": remaining_qty,
        "progress_pct": progress_pct,
        "arrival_status": status,
        "is_overdue": overdue_days > 0,
        "overdue_days": overdue_days,
        "qc_exception": bool(qc_reasons),
        "qc_exception_reasons": qc_reasons,
        "has_qty_discrepancy": bool(qty_reasons),
        "qty_discrepancy_reasons": qty_reasons,
        "receipt_count": len(normalized),
        "receipt_facts": normalized,
        "line_fulfillment": line_fulfillment,
        "latest_receipt_at": latest_receipt_at,
    }


def _order_completion_date(evaluation: dict[str, Any], expected: date) -> date:
    latest = evaluation.get("latest_receipt_at")
    return _normalize_date(latest) if latest else expected


def evaluate_supplier_scorecards(
    suppliers: Iterable[SupplierInfo],
    orders_with_receipts: Sequence[tuple[PurchaseOrderRecord, Sequence[ProcurementReceiptFact]]],
    as_of_date: date | str | datetime,
    *,
    window_days: int = SCORECARD_WINDOW_DAYS,
    min_sample: int = SCORECARD_MIN_SAMPLE,
) -> list[dict[str, Any]]:
    """Build supplier scorecards; never fabricate a score below min_sample."""
    as_of = _normalize_date(as_of_date)
    window_start = as_of - timedelta(days=window_days)
    evaluated = [
        (order, evaluate_purchase_order(order, receipts, as_of))
        for order, receipts in orders_with_receipts
    ]
    cards: list[dict[str, Any]] = []
    for supplier in suppliers:
        supplier_orders = [(o, e) for o, e in evaluated if o.supplier_id == supplier.supplier_id]
        completed_sample: list[tuple[dict[str, Any], PurchaseOrderRecord]] = []
        open_count = 0
        overdue_count = 0
        for order, ev in supplier_orders:
            if ev["arrival_status"] == ARRIVAL_RECEIVED:
                expected = _normalize_date(order.expected_arrival_date)
                completed_on = _order_completion_date(ev, expected)
                if window_start <= completed_on <= as_of:
                    completed_sample.append((ev, order))
            else:
                open_count += 1
                if ev["is_overdue"]:
                    overdue_count += 1

        on_time = late = timing_unknown = qc_exception_count = qty_discrepancy_count = 0
        ordered_total = received_total = qualified_total = 0
        for ev, order in completed_sample:
            expected = _normalize_date(order.expected_arrival_date)
            ordered_total += ev["ordered_qty"]
            received_total += ev["received_qty"]
            qualified_total += ev["qualified_qty"]
            if ev["qc_exception"]:
                qc_exception_count += 1
            if ev["has_qty_discrepancy"]:
                qty_discrepancy_count += 1
            receipts = ev["receipt_facts"]
            if not receipts or any(r["source_updated_at"] is None for r in receipts):
                timing_unknown += 1
                continue
            latest = _normalize_date(ev["latest_receipt_at"])
            if latest <= expected:
                on_time += 1
            else:
                late += 1

        sample_size = len(completed_sample)
        timed = on_time + late
        fill_rate_bps = (
            min(10000, half_up_int(received_total * 10000, ordered_total))
            if ordered_total > 0 else None
        )
        on_time_rate_bps: int | None = None
        score: float | None = None
        if sample_size < min_sample:
            status = SCORECARD_STATUS_INSUFFICIENT_SAMPLE
            message = f"样本不足（已完成采购单 {sample_size} 张，至少需要 {min_sample} 张），暂不评分"
        elif timed == 0:
            status = SCORECARD_STATUS_INSUFFICIENT_TIMING
            message = "已完成采购单缺少收货更新时间，无法判定准时率，暂不评分"
        else:
            status = SCORECARD_STATUS_SCORED
            on_time_rate_bps = half_up_int(on_time * 10000, timed)
            score = float(half_up_decimal(on_time_rate_bps, "1") / 100)
            message = f"近 {window_days} 天准时率 {score:.2f}%（按有收货时间戳的已完成采购单）"
        cards.append({
            "supplier_id": supplier.supplier_id,
            "supplier_name": supplier.name,
            "window_days": window_days,
            "window_start": window_start.isoformat(),
            "window_end": as_of.isoformat(),
            "min_sample": min_sample,
            "status": status,
            "score": score,
            "on_time_rate_bps": on_time_rate_bps,
            "message": message,
            "sample_size": sample_size,
            "completed_po_count": sample_size,
            "on_time_po_count": on_time,
            "late_po_count": late,
            "timing_unknown_po_count": timing_unknown,
            "open_po_count": open_count,
            "overdue_po_count": overdue_count,
            "qc_exception_po_count": qc_exception_count,
            "qty_discrepancy_po_count": qty_discrepancy_count,
            "ordered_qty_total": ordered_total,
            "received_qty_total": received_total,
            "qualified_qty_total": qualified_total,
            "fill_rate_bps": fill_rate_bps,
        })
    return cards


def build_order_timeline(
    order: PurchaseOrderRecord,
    receipts: Sequence[ProcurementReceiptFact],
    as_of_date: date | str | datetime,
) -> list[dict[str, Any]]:
    """Timeline from existing facts only; never invents shipped/customs events."""
    as_of = _normalize_date(as_of_date)
    expected = _normalize_date(order.expected_arrival_date)
    events: list[dict[str, Any]] = []
    created_iso = _dt_iso(order.created_at)
    if created_iso is not None:
        events.append({
            "kind": "ORDER_CREATED",
            "at": created_iso,
            "ref_id": order.po_no,
            "title": "采购单草稿创建",
            "detail": f"{order.po_no} · 供应商 {order.supplier_id}",
            "tone": "neutral",
        })
    expected_tone = "warning" if as_of > expected else "neutral"
    events.append({
        "kind": "EXPECTED_ARRIVAL",
        "at": f"{expected.isoformat()}T00:00:00.000",
        "ref_id": order.po_no,
        "title": "预计到货日",
        "detail": f"ETA {expected.isoformat()}",
        "tone": expected_tone,
    })
    for receipt in receipts:
        norm = normalize_receipt(receipt)
        tone = "danger" if norm["qc_exception"] else ("warning" if norm["has_qty_discrepancy"] else "success")
        detail = (
            f"计划 {norm['expected_qty']} / 实收 {norm['received_qty']} / 合格 {norm['qualified_qty']}"
            f" · 质检 {norm['inspection_status']}"
        )
        events.append({
            "kind": "RECEIPT",
            "at": norm["source_updated_at"],
            "ref_id": norm["receipt_id"],
            "title": f"收货事实 {norm['receipt_id']}",
            "detail": detail,
            "tone": tone,
        })
    events.sort(key=lambda e: (e["at"] is None, e["at"] or "", e["kind"], e["ref_id"]))
    return events


def summarize_procurement(
    orders_evaluated: Sequence[dict[str, Any]],
    scorecards: Sequence[dict[str, Any]],
    *,
    unlinked_receipts: Sequence[dict[str, Any]] = (),
    batches: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Build top-level summary card counts from evaluated orders/scorecards."""
    ordered = sum(1 for o in orders_evaluated if o["arrival_status"] == ARRIVAL_ORDERED)
    partial = sum(1 for o in orders_evaluated if o["arrival_status"] == ARRIVAL_PARTIAL_RECEIVED)
    received = sum(1 for o in orders_evaluated if o["arrival_status"] == ARRIVAL_RECEIVED)
    completed_sample = sum(int(c["sample_size"]) for c in scorecards)
    on_time = sum(int(c["on_time_po_count"]) for c in scorecards)
    late = sum(int(c["late_po_count"]) for c in scorecards)
    timing_unknown = sum(int(c["timing_unknown_po_count"]) for c in scorecards)
    timed = on_time + late
    on_time_rate_bps = (
        half_up_int(on_time * 10000, timed)
        if completed_sample >= SCORECARD_MIN_SAMPLE and timed > 0 else None
    )
    return {
        "po_total": len(orders_evaluated),
        "ordered_count": ordered,
        "partial_received_count": partial,
        "received_count": received,
        "open_order_count": ordered + partial,
        "overdue_po_count": sum(1 for o in orders_evaluated if o["is_overdue"]),
        "qc_exception_po_count": sum(1 for o in orders_evaluated if o["qc_exception"]),
        "qty_discrepancy_po_count": sum(1 for o in orders_evaluated if o["has_qty_discrepancy"]),
        "unlinked_receipt_count": len(unlinked_receipts),
        "open_order_amount_cents": sum(
            int(o["total_amount_cents"]) for o in orders_evaluated
            if o["arrival_status"] != ARRIVAL_RECEIVED
        ),
        "ordered_qty_total": sum(int(o["ordered_qty"]) for o in orders_evaluated),
        "received_qty_total": sum(int(o["received_qty"]) for o in orders_evaluated),
        "in_transit_batch_count": len(batches),
        "in_transit_qty_total": sum(int(b.get("qty") or 0) for b in batches),
        "supplier_count": len(scorecards),
        "scored_supplier_count": sum(1 for c in scorecards if c["status"] == SCORECARD_STATUS_SCORED),
        "insufficient_supplier_count": sum(
            1 for c in scorecards if c["status"] == SCORECARD_STATUS_INSUFFICIENT_SAMPLE
        ),
        "insufficient_timing_supplier_count": sum(
            1 for c in scorecards if c["status"] == SCORECARD_STATUS_INSUFFICIENT_TIMING
        ),
        "completed_po_count": completed_sample,
        "on_time_po_count": on_time,
        "late_po_count": late,
        "timing_unknown_po_count": timing_unknown,
        "on_time_rate_bps": on_time_rate_bps,
    }
