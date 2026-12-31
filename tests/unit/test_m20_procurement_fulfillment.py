# -*- coding: utf-8 -*-
"""M20 unit tests: procurement fulfillment pure rules."""
from __future__ import annotations

from datetime import date, datetime

from app.rules.procurement_fulfillment import (
    ProcurementReceiptFact,
    PurchaseOrderLine,
    PurchaseOrderRecord,
    SupplierInfo,
    build_order_timeline,
    evaluate_purchase_order,
    evaluate_supplier_scorecards,
    summarize_procurement,
)

AS_OF = date(2026, 12, 28)


def _order(
    *,
    po_no: str = "PO-2026-1201",
    supplier_id: str = "SUP-01",
    expected: date = date(2026, 12, 26),
    created_at: datetime = datetime(2026, 12, 15, 10, 0, 0),
    qty: int = 10,
) -> PurchaseOrderRecord:
    unit_cost = 600
    return PurchaseOrderRecord(
        po_no=po_no,
        supplier_id=supplier_id,
        warehouse_id="WH-US-01",
        expected_arrival_date=expected,
        created_at=created_at,
        total_amount_cents=qty * unit_cost,
        currency="USD",
        status="DRAFT",
        lines=(
            PurchaseOrderLine(
                line_no=1, sku_id="SKU-1001", title="合成商品 SKU-1001",
                qty=qty, unit_cost_cents=unit_cost, line_amount_cents=qty * unit_cost,
            ),
        ),
    )


def _receipt(**overrides) -> ProcurementReceiptFact:
    values = {
        "receipt_id": "RCV-001",
        "sku_id": "SKU-1001",
        "purchase_order_ref": "PO-2026-1201",
        "expected_qty": 10,
        "received_qty": 10,
        "qualified_qty": 10,
        "inspection_status": "PASSED",
        "source_ref": "WMS-RCV-001",
        "source_updated_at": datetime(2026, 12, 26, 9, 0, 0),
    }
    values.update(overrides)
    return ProcurementReceiptFact(**values)


def test_evaluate_order_received_on_time_has_no_exceptions():
    res = evaluate_purchase_order(_order(), [_receipt()], AS_OF)
    assert res["arrival_status"] == "RECEIVED"
    assert res["ordered_qty"] == 10
    assert res["received_qty"] == 10 and res["qualified_qty"] == 10
    assert res["remaining_qty"] == 0 and res["progress_pct"] == 100
    assert res["is_overdue"] is False and res["overdue_days"] == 0
    assert res["qc_exception"] is False and res["qc_exception_reasons"] == []
    assert res["has_qty_discrepancy"] is False
    assert res["line_fulfillment"][0]["arrival_status"] == "RECEIVED"
    assert res["receipt_facts"][0]["shortage_qty"] == 0


def test_evaluate_order_partial_received_and_overdue_are_independent_dimensions():
    res = evaluate_purchase_order(
        _order(expected=date(2026, 12, 20)),
        [_receipt(expected_qty=10, received_qty=4, qualified_qty=4, inspection_status="PASSED")],
        AS_OF,
    )
    assert res["arrival_status"] == "PARTIAL_RECEIVED"
    assert res["received_qty"] == 4 and res["remaining_qty"] == 6
    assert res["progress_pct"] == 40
    assert res["is_overdue"] is True and res["overdue_days"] == 8
    assert res["qc_exception"] is False
    assert res["has_qty_discrepancy"] is True
    assert "SHORT_RECEIVED" in res["qty_discrepancy_reasons"]
    assert res["line_fulfillment"][0]["arrival_status"] == "PARTIAL_RECEIVED"


def test_evaluate_order_ordered_and_overdue_boundary_is_inclusive_on_eta_day():
    not_due = evaluate_purchase_order(_order(expected=AS_OF), [], AS_OF)
    assert not_due["arrival_status"] == "ORDERED"
    assert not_due["received_qty"] == 0 and not_due["progress_pct"] == 0
    assert not_due["is_overdue"] is False and not_due["overdue_days"] == 0

    overdue = evaluate_purchase_order(_order(expected=date(2026, 12, 21)), [], AS_OF)
    assert overdue["arrival_status"] == "ORDERED"
    assert overdue["is_overdue"] is True and overdue["overdue_days"] == 7


def test_evaluate_order_qc_exception_and_quantity_discrepancy_flags():
    receipts = [
        _receipt(
            receipt_id="RCV-001", expected_qty=10, received_qty=8,
            qualified_qty=6, inspection_status="PARTIAL",
            source_updated_at=datetime(2026, 12, 26, 9, 0, 0),
        ),
        _receipt(
            receipt_id="RCV-002", expected_qty=2, received_qty=4,
            qualified_qty=4, inspection_status="PASSED",
            source_updated_at=datetime(2026, 12, 27, 9, 0, 0),
        ),
    ]
    res = evaluate_purchase_order(_order(), receipts, AS_OF)
    assert res["arrival_status"] == "RECEIVED"  # 8 + 4 >= 10
    assert res["received_qty"] == 12 and res["qualified_qty"] == 10
    assert res["progress_pct"] == 100
    assert res["qc_exception"] is True
    assert set(res["qc_exception_reasons"]) == {"QUALITY_DISCREPANCY"}
    assert res["has_qty_discrepancy"] is True
    assert set(res["qty_discrepancy_reasons"]) == {"SHORT_RECEIVED", "OVER_RECEIVED"}
    assert {r["receipt_id"]: r["qc_exception"] for r in res["receipt_facts"]} == {
        "RCV-001": True, "RCV-002": False,
    }


def test_pending_inspection_is_qc_exception_even_without_quantity_gap():
    res = evaluate_purchase_order(
        _order(),
        [_receipt(inspection_status="PENDING", qualified_qty=0, received_qty=10)],
        AS_OF,
    )
    assert res["qc_exception"] is True
    assert "PENDING_INSPECTION" in res["qc_exception_reasons"]
    assert "QUALITY_DISCREPANCY" in res["qc_exception_reasons"]


def test_supplier_scorecard_requires_three_completed_samples_and_does_not_fake_score():
    suppliers = [SupplierInfo("SUP-01", "合成供应商一")]
    orders = [
        (_order(po_no="PO-A"), [_receipt(receipt_id="R-A", purchase_order_ref="PO-A")]),
        (_order(po_no="PO-B", expected=date(2026, 12, 25)), [
            _receipt(receipt_id="R-B", purchase_order_ref="PO-B", source_updated_at=datetime(2026, 12, 26, 9, 0, 0)),
        ]),
    ]
    cards = evaluate_supplier_scorecards(suppliers, orders, AS_OF)
    card = cards[0]
    assert card["status"] == "INSUFFICIENT_SAMPLE"
    assert card["sample_size"] == 2
    assert card["score"] is None and card["on_time_rate_bps"] is None
    assert card["on_time_po_count"] == 1 and card["late_po_count"] == 1
    assert card["completed_po_count"] == 2
    assert card["fill_rate_bps"] == 10000


def test_supplier_scorecard_scored_with_timing_and_missing_timestamp_excluded():
    suppliers = [SupplierInfo("SUP-01", "合成供应商一")]
    orders = [
        (_order(po_no="PO-A"), [_receipt(receipt_id="R-A", purchase_order_ref="PO-A")]),
        (_order(po_no="PO-B"), [_receipt(receipt_id="R-B", purchase_order_ref="PO-B", source_updated_at=datetime(2026, 12, 27, 9, 0, 0))]),
        (_order(po_no="PO-C"), [_receipt(receipt_id="R-C", purchase_order_ref="PO-C", source_updated_at=None)]),
        (_order(po_no="PO-D"), [_receipt(receipt_id="R-D", purchase_order_ref="PO-D")]),
    ]
    card = evaluate_supplier_scorecards(suppliers, orders, AS_OF)[0]
    assert card["status"] == "SCORED"
    assert card["sample_size"] == 4
    assert card["on_time_po_count"] == 2 and card["late_po_count"] == 1
    assert card["timing_unknown_po_count"] == 1
    assert card["on_time_rate_bps"] == 6667
    assert card["score"] == 66.67


def test_supplier_scorecard_insufficient_timing_when_all_completed_missing_timestamps():
    suppliers = [SupplierInfo("SUP-01", "合成供应商一")]
    orders = [
        (_order(po_no=f"PO-{i}"), [_receipt(receipt_id=f"R-{i}", purchase_order_ref=f"PO-{i}", source_updated_at=None)])
        for i in range(3)
    ]
    card = evaluate_supplier_scorecards(suppliers, orders, AS_OF)[0]
    assert card["status"] == "INSUFFICIENT_TIMING"
    assert card["sample_size"] == 3
    assert card["timing_unknown_po_count"] == 3
    assert card["score"] is None and card["on_time_rate_bps"] is None
    assert card["on_time_po_count"] == 0 and card["late_po_count"] == 0


def test_supplier_scorecard_window_excludes_old_completed_orders_and_keeps_open_counts():
    suppliers = [SupplierInfo("SUP-01", "合成供应商一")]
    old = _order(po_no="PO-OLD", expected=date(2026, 8, 1), created_at=datetime(2026, 7, 1, 10, 0, 0))
    orders = [
        (old, [_receipt(receipt_id="R-OLD", purchase_order_ref="PO-OLD", source_updated_at=datetime(2026, 8, 2, 9, 0, 0))]),
        (_order(po_no="PO-1"), [_receipt(receipt_id="R-1", purchase_order_ref="PO-1")]),
        (_order(po_no="PO-2"), [_receipt(receipt_id="R-2", purchase_order_ref="PO-2")]),
        (_order(po_no="PO-3"), [_receipt(receipt_id="R-3", purchase_order_ref="PO-3")]),
        (_order(po_no="PO-OPEN", expected=date(2026, 12, 20)), []),
    ]
    card = evaluate_supplier_scorecards(suppliers, orders, AS_OF)[0]
    assert card["sample_size"] == 3
    assert card["status"] == "SCORED"
    assert card["on_time_po_count"] == 3
    assert card["open_po_count"] == 1 and card["overdue_po_count"] == 1


def test_timeline_uses_only_existing_facts_and_keeps_missing_timestamp_null():
    order = _order()
    receipts = [
        _receipt(receipt_id="R-1", source_updated_at=datetime(2026, 12, 26, 9, 30, 0)),
        _receipt(receipt_id="R-2", source_updated_at=None, purchase_order_ref="PO-2026-1201"),
    ]
    events = build_order_timeline(order, receipts, AS_OF)
    kinds = [e["kind"] for e in events]
    assert kinds.count("ORDER_CREATED") == 1
    assert kinds.count("EXPECTED_ARRIVAL") == 1
    assert kinds.count("RECEIPT") == 2
    missing = [e for e in events if e["kind"] == "RECEIPT" and e["at"] is None]
    assert len(missing) == 1 and missing[0]["ref_id"] == "R-2"
    assert all("SHIPPED" not in e["kind"] for e in events)


def test_summarize_procurement_counts_statuses_and_supplier_rates():
    orders = [
        evaluate_purchase_order(_order(po_no="PO-1", expected=date(2026, 12, 20)), [], AS_OF),
        evaluate_purchase_order(
            _order(po_no="PO-2", expected=date(2026, 12, 28)),
            [_receipt(receipt_id="R-2", purchase_order_ref="PO-2", received_qty=5, qualified_qty=5)],
            AS_OF,
        ),
        evaluate_purchase_order(_order(po_no="PO-3"), [_receipt(receipt_id="R-3", purchase_order_ref="PO-3")], AS_OF),
    ]
    suppliers = [SupplierInfo("SUP-01", "合成供应商一")]
    cards = evaluate_supplier_scorecards(
        suppliers,
        [
            (_order(po_no="PO-1", expected=date(2026, 12, 20)), []),
            (_order(po_no="PO-2", expected=date(2026, 12, 28)), [
                _receipt(receipt_id="R-2", purchase_order_ref="PO-2", received_qty=5, qualified_qty=5),
            ]),
            (_order(po_no="PO-3"), [_receipt(receipt_id="R-3", purchase_order_ref="PO-3")]),
        ],
        AS_OF,
    )
    summary = summarize_procurement(orders, cards, unlinked_receipts=[{"receipt_id": "R-X"}], batches=[{"qty": 7}])
    assert summary["po_total"] == 3
    assert summary["ordered_count"] == 1
    assert summary["partial_received_count"] == 1
    assert summary["received_count"] == 1
    assert summary["open_order_count"] == 2
    assert summary["overdue_po_count"] == 1
    assert summary["unlinked_receipt_count"] == 1
    assert summary["in_transit_batch_count"] == 1 and summary["in_transit_qty_total"] == 7
    assert summary["supplier_count"] == 1
    assert summary["completed_po_count"] == 1
    assert summary["on_time_rate_bps"] is None  # sample < 3, do not show misleading rate
