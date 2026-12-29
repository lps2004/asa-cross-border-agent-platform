# -*- coding: utf-8 -*-
"""Pure execution contracts (constants, payload selection and error mapping)."""
from __future__ import annotations

from typing import Any

from app.decisions.gate_ledger import parse_json
from app.domain.errors import AppError, ErrorCode

TRANSIENT_CODES = {
    ErrorCode.TOOL_TIMEOUT,
    ErrorCode.TOOL_EXECUTION_FAILED,
    ErrorCode.CONNECTOR_UNAVAILABLE,
}
ACTION_KIND = {
    "replenishment": "replenish",
    "refund": "refund",
    "address_change": "address_change",
    "internal_ticket": "internal_ticket",
}
WRITE_ACTIONS = {
    "replenishment": ["create_purchase_order_draft", "create_shipping_order"],
    "refund": ["refund"],
    "address_change": ["address_change"],
    "internal_ticket": ["create_internal_ticket"],
}


def payment_error(code_text: str | None, message: str = "") -> AppError:
    try:
        code = ErrorCode(str(code_text or ""))
    except ValueError:
        code = ErrorCode.CHANGE_NOT_APPLYABLE
    return AppError(code, message or code.value)


def effective_payload(change: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
    action = change["action"]
    payload = parse_json(change["payload_json"]) or {}
    if action != "replenishment":
        return payload
    decision_json = parse_json(gate.get("decision_json")) if gate else None
    approved = (decision_json or {}).get("approved_sku_ids")
    if not approved:
        raise AppError(ErrorCode.APPROVAL_MISMATCH, "approved_sku_ids missing in gate decision")
    approved = sorted(approved)
    lines = sorted(payload.get("lines") or [], key=lambda x: x["sku_id"])
    selected = [l for l in lines if l["sku_id"] in set(approved)]
    if len(selected) != len(approved):
        raise AppError(ErrorCode.APPROVAL_MISMATCH, "approved_sku_ids not all present in staged lines")
    effective = dict(payload)
    effective["approved_sku_ids"] = approved
    effective["lines"] = selected
    effective["staged_sku_ids"] = sorted(l["sku_id"] for l in lines)
    effective["total_cost_cents"] = sum(int(l["est_cost_cents"]) for l in selected)
    return effective