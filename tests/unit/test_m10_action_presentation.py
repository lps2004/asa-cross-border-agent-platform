# -*- coding: utf-8 -*-
"""M10-T1 unit tests: human-readable action/approval presentation helpers."""
from __future__ import annotations

from app.execution.presentation import action_label, summarize_action_payload, write_action_labels


def test_action_and_write_action_labels():
    assert action_label("replenishment") == "补货申请"
    assert action_label("refund") == "退款申请"
    assert action_label("address_change") == "修改地址申请"
    assert action_label("internal_ticket") == "内部工单"
    assert write_action_labels("replenishment") == ["采购单草稿", "头程运输单"]
    assert write_action_labels("refund") == ["退款"]
    assert write_action_labels("address_change") == ["改址"]
    assert write_action_labels("internal_ticket") == ["内部工单"]
    # unknown values degrade safely, never crash read models
    assert action_label("unknown_action") == "unknown_action"
    assert write_action_labels("unknown_action") == []


def test_summarize_replenishment_payload_lists_staged_skus_and_cost():
    payload = {
        "warehouse_id": "WH-US-01",
        "budget_cents": 300000,
        "lines": [
            {"sku_id": "SKU-1001", "qty": 10, "transport": "air", "est_cost_cents": 20000},
            {"sku_id": "SKU-1002", "qty": 6, "transport": "sea", "est_cost_cents": 16000},
        ],
    }
    summary = summarize_action_payload("replenishment", payload, amount_cents=36000)
    assert summary["action_label"] == "补货申请"
    assert summary["target"] == "WH-US-01"
    assert summary["staged_sku_ids"] == ["SKU-1001", "SKU-1002"]
    assert [item["sku_id"] for item in summary["staged_items"]] == ["SKU-1001", "SKU-1002"]
    assert summary["staged_items"][0]["qty"] == 10
    assert summary["staged_items"][0]["est_cost_cents"] == 20000
    assert "WH-US-01" in summary["summary"] and "¥360.00" in summary["summary"]
    assert "¥3,000.00" in summary["summary"]


def test_summarize_refund_address_and_ticket_payloads_degrade_safely():
    refund = summarize_action_payload("refund", {
        "order_no": "ORD-DEMO-0001", "reason_code": "QUALITY",
        "lines": [{"item_id": 1, "qty": 1, "line_refund_cents": 12000}],
        "requested_total_cents": 12000, "whole_order": False,
    }, amount_cents=12000)
    assert refund["action_label"] == "退款申请" and refund["target"] == "ORD-DEMO-0001"
    assert "¥120.00" in refund["summary"]
    assert refund["staged_items"][0]["item_id"] == 1

    addr = summarize_action_payload("address_change", {"order_no": "ORD-DEMO-0001"})
    assert addr["action_label"] == "修改地址申请" and addr["target"] == "ORD-DEMO-0001"
    assert addr["staged_items"] == []

    ticket = summarize_action_payload("internal_ticket", {"order_no": "ORD-DEMO-0001", "subject": "核实物流"})
    assert ticket["action_label"] == "内部工单" and "核实物流" in ticket["summary"]
    assert summarize_action_payload("unknown_action", {})["action_label"] == "unknown_action"