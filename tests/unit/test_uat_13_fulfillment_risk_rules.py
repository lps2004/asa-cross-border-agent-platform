# -*- coding: utf-8 -*-
"""UAT-13: fulfillment risk rules."""
from __future__ import annotations

from app.rules.fulfillment import evaluate_fulfillment_risk

AS_OF = "2026-12-28T12:00:00+08:00"


def test_promise_passed_not_shipped_is_risk_and_cancelled_excluded():
    orders = [
        {"order_id": "SO-1", "status": "PAID", "promise_at": "2026-12-28T08:00:00+08:00",
         "warehouse_id": "WH-US-01", "carrier": "UPS"},
        {"order_id": "SO-2", "status": "PAID", "promise_at": "2026-12-28T10:00:00+08:00",
         "warehouse_id": "WH-US-01"},
        {"order_id": "SO-3", "status": "CANCELLED", "promise_at": "2026-12-27T08:00:00+08:00"},
        {"order_id": "SO-4", "status": "PAID", "promise_at": "2026-12-27T06:00:00+08:00"},
        {"order_id": "SO-5", "status": "PAID", "promise_at": "2026-12-28T18:00:00+08:00"},
    ]
    outbound = {
        "SO-2": {"status": "SHIPPED", "shipped_at": "2026-12-28T09:00:00+08:00"},
        "SO-4": {"status": "PENDING"},
    }
    res = evaluate_fulfillment_risk(orders, AS_OF, outbound_by_order=outbound)
    assert res["excluded_cancelled"] == ["SO-3"]
    assert res["risk_count"] == 2
    assert [r["order_id"] for r in res["risks"]] == ["SO-4", "SO-1"]  # longer overdue first
    assert res["risks"][0]["severity"] == "HIGH" and res["risks"][0]["reason_code"] == "PROMISE_BREACH_NOT_SHIPPED"
    assert res["risks"][1]["severity"] == "MEDIUM" and res["risks"][1]["overdue_hours"] == 4.0
    assert res["normal_pending"] == ["SO-5"]
    assert res["evaluated"] == 4  # cancelled order excluded from evaluated normal pool


def test_shipped_order_is_not_risk_even_when_outbound_status_missing():
    orders = [{"order_id": "SO-9", "status": "PAID", "promise_at": "2026-12-27T08:00:00+08:00"}]
    res = evaluate_fulfillment_risk(
        orders, AS_OF, outbound_by_order={"SO-9": {"status": "PENDING", "outbound_at": "2026-12-27T09:00:00+08:00"}},
    )
    assert res["risk_count"] == 0 and res["evaluated"] == 1