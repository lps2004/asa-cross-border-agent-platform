# -*- coding: utf-8 -*-
"""M4 unit tests: effective subset payload, 5-action map, CRM sandbox semantics."""
from __future__ import annotations

import json

import pytest

from app.domain.errors import AppError, ErrorCode
from app.execution.service import ExecutionService, WRITE_ACTIONS
from app.infrastructure.util import canonical_json
from services.crm.service import CrmTicketService

NOW = "2026-12-28T12:00:00+08:00"


def test_effective_payload_filters_approved_subset_and_recomputes_total():
    payload = {
        "warehouse_id": "WH-US-01",
        "snapshot_version": 1,
        "snapshot_hash": "h" * 64,
        "lines": [
            {"sku_id": "SKU-1001", "qty": 10, "est_cost_cents": 1000, "classification": "STOCKOUT_RISK"},
            {"sku_id": "SKU-1002", "qty": 20, "est_cost_cents": 2000, "classification": "PROMO_STOCK"},
            {"sku_id": "SKU-1003", "qty": 30, "est_cost_cents": 3000, "classification": "REGULAR"},
        ],
        "total_cost_cents": 6000,
    }
    change = {"action": "replenishment", "payload_json": canonical_json(payload)}
    gate = {"decision_json": json.dumps({"approved_sku_ids": ["SKU-1003", "SKU-1001"]})}
    effective = ExecutionService._effective_payload(change, gate)
    assert effective["approved_sku_ids"] == ["SKU-1001", "SKU-1003"]
    assert [l["sku_id"] for l in effective["lines"]] == ["SKU-1001", "SKU-1003"]
    assert effective["total_cost_cents"] == 4000
    assert effective["staged_sku_ids"] == ["SKU-1001", "SKU-1002", "SKU-1003"]

    gate_bad = {"decision_json": json.dumps({"approved_sku_ids": ["SKU-9999"]})}
    with pytest.raises(AppError) as exc:
        ExecutionService._effective_payload(change, gate_bad)
    assert exc.value.code == ErrorCode.APPROVAL_MISMATCH


def test_five_write_actions_are_explicitly_mapped():
    flattened = [a for actions in WRITE_ACTIONS.values() for a in actions]
    assert set(flattened) == {
        "create_purchase_order_draft",
        "create_shipping_order",
        "create_internal_ticket",
        "refund",
        "address_change",
    }
    assert WRITE_ACTIONS["replenishment"] == ["create_purchase_order_draft", "create_shipping_order"]
    assert WRITE_ACTIONS["refund"] == ["refund"]
    assert WRITE_ACTIONS["address_change"] == ["address_change"]
    assert WRITE_ACTIONS["internal_ticket"] == ["create_internal_ticket"]


def test_crm_ticket_internal_only_idempotent_and_verified(tmp_path):
    svc = CrmTicketService(tmp_path / "crm.sqlite3")
    payload = {
        "order_no": "SO-20261120-0033",
        "subject": "核实退款进度",
        "detail": "内部核查退款入账状态，不通知客户",
        "internal_only": True,
    }
    first = svc.execute_ticket("CHG-CRM-TEST-0001", payload, operator="X01")
    assert first["state"] == "SUCCEEDED" and first["reused"] is False
    receipt = first["receipt"]
    assert receipt["ticket_no"].startswith("CT-")
    assert receipt["internal_only"] is True
    assert receipt["customer_notified"] is False
    assert receipt["notifications_sent"] == []
    assert receipt["write_actions"] == ["create_internal_ticket"]

    replay = svc.execute_ticket("CHG-CRM-TEST-0001", payload, operator="X01")
    assert replay["reused"] is True and replay["receipt"]["ticket_no"] == receipt["ticket_no"]
    assert len(svc.list_tickets()) == 1

    other = dict(payload, subject="different")
    with pytest.raises(AppError) as exc:
        svc.execute_ticket("CHG-CRM-TEST-0001", other, operator="X01")
    assert exc.value.code == ErrorCode.IDEMPOTENCY_CONFLICT

    with pytest.raises(AppError) as exc:
        svc.execute_ticket(
            "CHG-CRM-TEST-0002", dict(payload, internal_only=False), operator="X01",
        )
    assert exc.value.code == ErrorCode.INTERNAL_TICKET_ONLY

    verified = svc.verify_ticket("CHG-CRM-TEST-0001", payload)
    assert verified["verify_state"] == "OK"
    assert {c["code"] for c in verified["checks"]} == {"V-C01", "V-C02", "V-C03", "V-C04", "V-C05"}