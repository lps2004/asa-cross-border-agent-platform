# -*- coding: utf-8 -*-
"""Human-readable presentation of write-action payloads for approval/execution UIs.

The raw payloads remain the source of truth for the decision/execution services; this
module only builds additive read-model fields so existing API clients stay compatible.
"""
from __future__ import annotations

from typing import Any

ACTION_LABELS: dict[str, str] = {
    "replenishment": "补货申请",
    "refund": "退款申请",
    "address_change": "修改地址申请",
    "internal_ticket": "内部工单",
}

WRITE_ACTION_LABELS: dict[str, str] = {
    "create_purchase_order_draft": "采购单草稿",
    "create_shipping_order": "头程运输单",
    "refund": "退款",
    "address_change": "改址",
    "create_internal_ticket": "内部工单",
}

WRITE_ACTIONS_BY_ACTION: dict[str, list[str]] = {
    "replenishment": ["create_purchase_order_draft", "create_shipping_order"],
    "refund": ["refund"],
    "address_change": ["address_change"],
    "internal_ticket": ["create_internal_ticket"],
}


def action_label(action: str | None) -> str:
    if not action:
        return "未知动作"
    return ACTION_LABELS.get(action, action)


def write_action_labels(action: str | None, write_actions: list[str] | None = None) -> list[str]:
    codes = write_actions if write_actions else WRITE_ACTIONS_BY_ACTION.get(action or "", [])
    return [WRITE_ACTION_LABELS.get(code, code) for code in codes]


def _fmt_money(cents: Any) -> str:
    try:
        value = int(cents or 0)
    except (TypeError, ValueError):
        value = 0
    return f"¥{value / 100:,.2f}"


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def summarize_action_payload(
    action: str | None,
    payload: dict[str, Any] | None,
    *,
    amount_cents: int | None = None,
) -> dict[str, Any]:
    """Return additive summary fields for one staged change payload."""
    data = payload if isinstance(payload, dict) else {}
    label = action_label(action)
    target = ""
    summary = label
    staged_items: list[dict[str, Any]] = []

    if action == "replenishment":
        target = str(data.get("warehouse_id") or "")
        raw_lines = data.get("lines") or []
        for line in raw_lines:
            if not isinstance(line, dict):
                continue
            staged_items.append({
                "sku_id": str(line.get("sku_id") or ""),
                "warehouse_id": str(line.get("warehouse_id") or target),
                "supplier_id": line.get("supplier_id"),
                "qty": _as_int(line.get("qty")),
                "transport": line.get("transport"),
                "unit_cost_cents": line.get("unit_cost_cents"),
                "est_cost_cents": _as_int(line.get("est_cost_cents")),
                "arrival_date": line.get("arrival_date"),
                "classification": line.get("classification"),
            })
        total = sum(_as_int(item.get("est_cost_cents")) for item in staged_items)
        if total <= 0:
            total = _as_int(data.get("total_cost_cents") or amount_cents)
        summary = f"仓库 {target or '—'} 补货 {len(staged_items)} 个 SKU，预计成本 {_fmt_money(total)}"
        budget = data.get("budget_cents")
        if budget is not None:
            summary += f"（预算 {_fmt_money(budget)}）"
    elif action == "refund":
        target = str(data.get("order_no") or "")
        raw_lines = data.get("lines") or data.get("items") or []
        for line in raw_lines:
            if not isinstance(line, dict):
                continue
            staged_items.append({
                "item_id": line.get("item_id"),
                "sku_id": line.get("sku_id"),
                "qty": _as_int(line.get("qty")),
                "line_refund_cents": _as_int(
                    line.get("line_refund_cents", line.get("refund_cents", 0))
                ),
            })
        total = _as_int(data.get("requested_total_cents") or amount_cents)
        if total <= 0:
            total = sum(_as_int(item.get("line_refund_cents")) for item in staged_items)
        reason = data.get("reason_code") or "未注明原因"
        scope_text = "整单退款" if data.get("whole_order") else f"{len(staged_items)} 个商品行"
        summary = f"订单 {target or '—'} 申请退款 {_fmt_money(total)}（{reason}，{scope_text}）"
    elif action == "address_change":
        target = str(data.get("order_no") or "")
        summary = f"订单 {target or '—'} 申请修改收货地址"
    elif action == "internal_ticket":
        target = str(data.get("order_no") or "")
        subject = str(data.get("subject") or "未填写主题")
        summary = f"订单 {target or '—'} 创建内部工单：{subject}"
    else:
        summary = f"{label}（{target or '无目标对象'}）"

    staged_sku_ids = [
        str(item.get("sku_id")) for item in staged_items
        if item.get("sku_id") not in (None, "")
    ]
    return {
        "action_label": label,
        "target": target,
        "summary": summary,
        "staged_items": staged_items,
        "staged_sku_ids": staged_sku_ids,
        "write_action_labels": write_action_labels(action, data.get("write_actions")),
    }