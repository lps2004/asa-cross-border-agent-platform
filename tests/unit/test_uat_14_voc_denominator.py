# -*- coding: utf-8 -*-
"""UAT-14: VOC complaint rate denominator/dedup/completeness."""
from __future__ import annotations

from decimal import Decimal

from app.rules.voc import compute_voc_complaint_rate


def _signed(n: int = 100):
    return [{"order_id": f"SO-{i:04d}", "signed_at": "2026-12-20T10:00:00+08:00"} for i in range(n)]


def test_three_complaints_same_order_count_once_and_internal_tickets_ignored():
    complaints = [
        {"order_id": "SO-0001", "ticket_id": "T1"},
        {"order_id": "SO-0001", "ticket_id": "T2"},
        {"order_id": "SO-0001", "ticket_id": "T3"},
    ] + [{"order_id": f"SO-{i:04d}", "ticket_id": f"T{i}"} for i in range(2, 13)]
    internal = [{"order_id": f"SO-{i:04d}", "source": "INTERNAL_TICKET"} for i in range(50, 70)]
    res = compute_voc_complaint_rate(_signed(100), complaints, internal_tickets=internal)
    assert res["status"] == "OK"
    assert res["signed_orders"] == 100 and res["complaint_orders"] == 12
    assert res["rate"] == Decimal("0.1200")
    assert res["rate_percent"] == Decimal("12.00")
    assert res["internal_tickets_ignored"] == 20


def test_incomplete_multi_package_blocks_rate_instead_of_fake_denominator():
    res = compute_voc_complaint_rate(_signed(100), [{"order_id": "SO-0001"}], packages_complete=False)
    assert res["status"] == "BLOCKED" and res["error_code"] == "DATA_INCOMPLETE"
    assert res["rate"] is None and res["rate_percent"] is None


def test_window_filters_signed_orders_and_cancelled_complaints_not_counted():
    signed = [
        {"order_id": "SO-IN", "signed_at": "2026-12-20T10:00:00+08:00"},
        {"order_id": "SO-OUT", "signed_at": "2026-11-01T10:00:00+08:00"},
    ]
    res = compute_voc_complaint_rate(
        signed,
        [{"order_id": "SO-IN"}, {"order_id": "SO-IN", "status": "INVALID"}, {"order_id": "SO-OUT"}],
        window_start="2026-12-01T00:00:00+08:00", window_end="2026-12-28T23:59:59+08:00",
    )
    assert res["signed_orders"] == 1 and res["complaint_order_ids"] == ["SO-IN"]
    assert res["rate_percent"] == Decimal("100.00")
    no_den = compute_voc_complaint_rate([], [])
    assert no_den["status"] == "BLOCKED" and no_den["rate"] is None