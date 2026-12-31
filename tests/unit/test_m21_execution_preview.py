# -*- coding: utf-8 -*-
"""M21 unit tests: pure execution preflight preview builder."""
from __future__ import annotations

from datetime import datetime

from app.execution.preview import build_change_preview

NOW = datetime(2026, 12, 31, 12, 0, 0)


def _payload() -> dict:
    return {
        "warehouse_id": "WH-US-01",
        "plan_calc_id": "CALC-1",
        "policy_version": "SP-2027-04-v5",
        "snapshot_version": 3,
        "snapshot_hash": "hash-v3",
        "as_of": "2026-12-28T12:00:00+08:00",
        "demand_valid_until": "2026-12-31T16:00:00",
        "budget_cents": 20000,
        "lines": [
            {
                "sku_id": "SKU-1001", "warehouse_id": "WH-US-01", "supplier_id": "SUP-01",
                "qty": 10, "unit_cost_cents": 600, "est_cost_cents": 6000, "transport": "sea",
                "arrival_date": "2027-01-20", "latest_order_date": "2026-12-30", "classification": "STOCKOUT_RISK",
            },
            {
                "sku_id": "SKU-1002", "warehouse_id": "WH-US-01", "supplier_id": "SUP-01",
                "qty": 20, "unit_cost_cents": 500, "est_cost_cents": 10000, "transport": "air",
                "arrival_date": "2027-01-08", "latest_order_date": "2026-12-31", "classification": "REGULAR",
            },
            {
                "sku_id": "SKU-1003", "warehouse_id": "WH-US-01", "supplier_id": "SUP-02",
                "qty": 5, "unit_cost_cents": 1000, "est_cost_cents": 5000, "transport": "sea",
                "arrival_date": "2027-01-25", "latest_order_date": "2027-01-02", "classification": "PROMO_STOCK",
            },
        ],
    }


def _current_plan() -> dict:
    return {
        "plan_calc_id": "CALC-1",
        "policy_version": "SP-2027-04-v5",
        "snapshot_version": 3,
        "snapshot_hash": "hash-v3",
        "as_of": "2026-12-28T12:00:00+08:00",
        "summary": {"suggestion_count": 3, "total_cost_cents": 21000, "budget_cents": 20000},
        "lines": [
            {"sku_id": "SKU-1001", "suggested_qty": 10, "transport": "sea", "arrival_date": "2027-01-20", "latest_order_date": "2026-12-30"},
            {"sku_id": "SKU-1002", "suggested_qty": 20, "transport": "air", "arrival_date": "2027-01-08", "latest_order_date": "2026-12-31"},
            {"sku_id": "SKU-1003", "suggested_qty": 5, "transport": "sea", "arrival_date": "2027-01-25", "latest_order_date": "2027-01-02"},
        ],
        "citations": ["snapshot:3:inventory_snapshots", "workbench:v5:CALC-1"],
    }


def _procurement() -> dict:
    return {
        "suppliers": [
            {
                "supplier_id": "SUP-01", "supplier_name": "深圳 A 供应商",
                "status": "INSUFFICIENT_SAMPLE", "score": None, "on_time_rate_bps": None,
                "sample_size": 1, "min_sample": 3, "completed_po_count": 1,
                "open_po_count": 2, "overdue_po_count": 1, "qc_exception_po_count": 0,
                "qty_discrepancy_po_count": 0,
                "message": "样本不足（已完成采购单 1 张，至少需要 3 张），暂不评分",
            },
            {
                "supplier_id": "SUP-02", "supplier_name": "宁波 B 供应商",
                "status": "SCORED", "score": 75.0, "on_time_rate_bps": 7500,
                "sample_size": 4, "min_sample": 3, "completed_po_count": 4,
                "open_po_count": 1, "overdue_po_count": 0, "qc_exception_po_count": 1,
                "qty_discrepancy_po_count": 0, "window_days": 90,
                "message": "近 90 天准时率 75.00%（按有收货时间戳的已完成采购单）",
            },
        ],
        "orders": [],
        "citations": ["purchase_orders:WH-US-01:2", "purchase_order:PO-2026-1001"],
    }


def _row(**overrides) -> dict:
    payload = overrides.pop("payload", _payload())
    row = {
        "change_id": "CHG-1",
        "action": "replenishment",
        "status": "APPROVED",
        "gate_id": "G-1",
        "gate_status": "APPROVED",
        "decision_json": {"approved_sku_ids": ["SKU-1001", "SKU-1002"]},
        "task_status": "READY",
        "run_status": "IN_PROGRESS",
        "execution_state": None,
        "blocked_reason": None,
        "amount_cents": 21000,
        "expires_at": datetime(2026, 12, 31, 12, 20, 0),
        "apply_expires_at": datetime(2026, 12, 31, 12, 15, 0),
        "demand_valid_until": datetime(2026, 12, 31, 16, 0, 0),
        "payload": payload,
        "payload_json": payload,
    }
    row.update(overrides)
    return row


def test_approved_partial_scope_previews_only_approved_lines_and_exact_groups():
    preview = build_change_preview(
        _row(), current_plan=_current_plan(), procurement=_procurement(), now=NOW,
    )
    assert preview["preview_level"] == "FULL"
    assert preview["execution_ready"] is True
    assert preview["blocking_reasons"] == []
    assert preview["scope_basis"] == "GATE_DECISION"
    assert preview["approved_sku_ids"] == ["SKU-1001", "SKU-1002"]
    assert preview["approved_amount_cents"] == 16000
    assert preview["writes_performed"] == 0
    writes = preview["expected_writes"]
    assert writes["writes_performed"] == 0
    assert writes["write_actions"] == ["create_purchase_order_draft", "create_shipping_order"]
    assert writes["purchase_order_count"] == 1 and writes["shipping_order_count"] == 2
    po = writes["purchase_orders"][0]
    assert po["supplier_id"] == "SUP-01" and po["supplier_name"] == "深圳 A 供应商"
    assert po["total_qty"] == 30 and po["total_amount_cents"] == 16000
    assert po["expected_arrival_date"] == "2027-01-20"
    assert [line["sku_id"] for line in po["lines"]] == ["SKU-1001", "SKU-1002"]
    assert all("po_no" not in item and "draft_key" in item for item in writes["purchase_orders"])
    so_keys = [(so["supplier_id"], so["transport_mode"]) for so in writes["shipping_orders"]]
    assert so_keys == [("SUP-01", "air"), ("SUP-01", "sea")]
    assert preview["budget"] == {
        "total_cost_cents": 16000, "budget_cents": 20000, "budget_ok": True, "utilization_bps": 8000,
    }
    assert preview["validity"]["effective_deadline"] == "2026-12-31T12:15:00"
    assert preview["validity"]["remaining_seconds"] == 900
    assert preview["plan_comparison"]["reason"] == "STILL_VALID"
    assert preview["plan_comparison"]["changed"] is False


def test_supplier_risks_never_fabricate_score_when_sample_insufficient():
    preview = build_change_preview(
        _row(status="PENDING_GATE", gate_status="PENDING", decision_json=None, task_status="WAITING_GATE"),
        current_plan=_current_plan(), procurement=_procurement(), now=NOW,
    )
    risks = {item["supplier_id"]: item for item in preview["supplier_risks"]}
    assert risks["SUP-01"]["sample_insufficient"] is True
    assert risks["SUP-01"]["score"] is None and risks["SUP-01"]["on_time_rate_bps"] is None
    assert any("样本不足" in note for note in risks["SUP-01"]["risk_notes"])
    assert any("逾期" in note for note in risks["SUP-01"]["risk_notes"])
    assert risks["SUP-02"]["score"] == 75.0 and risks["SUP-02"]["on_time_rate_bps"] == 7500
    assert any("质检异常" in note for note in risks["SUP-02"]["risk_notes"])
    assert preview["citations"] == [
        "snapshot:3:inventory_snapshots", "workbench:v5:CALC-1",
        "purchase_orders:WH-US-01:2", "purchase_order:PO-2026-1001",
    ]


def test_pending_change_previews_requested_all_and_blocks_execution():
    row = _row(status="PENDING_GATE", gate_status="PENDING", decision_json=None, task_status="WAITING_GATE")
    preview = build_change_preview(row, current_plan=_current_plan(), procurement=_procurement(), now=NOW)
    assert preview["execution_ready"] is False
    assert [item["code"] for item in preview["blocking_reasons"]] == ["GATE_NOT_APPROVED"]
    assert preview["scope_basis"] == "REQUESTED_ALL"
    assert preview["approved_sku_ids"] == ["SKU-1001", "SKU-1002", "SKU-1003"]
    assert preview["approved_amount_cents"] == 21000
    assert preview["expected_writes"]["purchase_order_count"] == 2
    assert preview["expected_writes"]["shipping_order_count"] == 3
    assert preview["budget"]["budget_ok"] is False
    assert preview["budget"]["total_cost_cents"] == 21000


def test_apply_window_expired_is_blocked_and_reports_zero_remaining():
    row = _row(apply_expires_at=datetime(2026, 12, 31, 11, 0, 0))
    preview = build_change_preview(row, current_plan=_current_plan(), procurement=_procurement(), now=NOW)
    assert preview["execution_ready"] is False
    assert any(item["code"] == "APPROVAL_APPLY_EXPIRED" for item in preview["blocking_reasons"])
    assert preview["validity"]["validity_state"] == "EXPIRED"
    assert preview["validity"]["expired_reason"] == "APPLY_EXPIRED"
    assert preview["validity"]["remaining_seconds"] == 0


def test_demand_expired_requires_replan_even_before_approval():
    row = _row(
        status="PENDING_GATE", gate_status="PENDING", decision_json=None,
        demand_valid_until=datetime(2026, 12, 31, 10, 0, 0),
    )
    preview = build_change_preview(row, current_plan=_current_plan(), procurement=_procurement(), now=NOW)
    codes = [item["code"] for item in preview["blocking_reasons"]]
    assert "GATE_NOT_APPROVED" in codes and "PLAN_EXPIRED" in codes
    assert preview["validity"]["validity_state"] == "EXPIRED"
    assert preview["validity"]["replan_available"] is True


def test_plan_drift_and_preflight_error_block_execution():
    drifted = _current_plan()
    drifted["plan_calc_id"] = "CALC-2"
    drifted["lines"][0]["suggested_qty"] = 12
    preview = build_change_preview(
        _row(), current_plan=drifted, procurement=_procurement(), now=NOW,
        preflight_error={"code": "REPLAN_REQUIRED", "message": "inventory snapshot changed after stage"},
    )
    assert preview["execution_ready"] is False
    assert preview["plan_comparison"]["changed"] is True
    assert any(item["code"] == "REPLAN_REQUIRED" for item in preview["blocking_reasons"])
    assert len([item for item in preview["blocking_reasons"] if item["code"] == "REPLAN_REQUIRED"]) == 1


def test_non_replenishment_preview_is_basic_and_ready():
    row = _row(
        action="refund", amount_cents=5000, decision_json=None, payload={"order_no": "SO-1", "lines": []},
    )
    preview = build_change_preview(row, now=NOW)
    assert preview["preview_level"] == "BASIC"
    assert preview["execution_ready"] is True
    assert preview["blocking_reasons"] == []
    assert preview["scope_basis"] == "GATE_DECISION"
    assert preview["expected_writes"]["write_actions"] == ["refund"]
    assert preview["expected_writes"]["purchase_orders"] == []
    assert preview["plan_comparison"] is None
    assert preview["supplier_risks"] == []
    assert preview["writes_performed"] == 0
