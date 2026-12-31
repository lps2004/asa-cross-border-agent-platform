# -*- coding: utf-8 -*-
"""Read-only replan comparison for expired/stale replenishment changes (v5)."""
from __future__ import annotations

from typing import Any

from app.decisions.gate_ledger import parse_json
from app.domain.errors import AppError, ErrorCode
from app.execution.validity import derive_validity_fields
from app.infrastructure.db import business_connect
from app.infrastructure.util import now_db


def _owner_tenant(ctx, user_id: str) -> str | None:
    conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tenant_id FROM users WHERE user_id=%s", (user_id,))
            row = cur.fetchone()
            return row["tenant_id"] if row else None
    finally:
        conn.close()


def load_change_for_replan(ctx, change_id: str) -> dict[str, Any]:
    """Load a replenishment change for compare with the same tenant/owner scope as approvals."""
    conn = business_connect("control", ctx.runtime.control_database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT c.*, s.user_id AS session_user_id, g.gate_id, g.status AS gate_status, "
                " g.expires_at AS gate_expires_at, t.status AS task_status, t.blocked_reason "
                "FROM changes c LEFT JOIN sessions s ON s.session_id=c.session_id "
                "LEFT JOIN gates g ON g.change_id=c.change_id "
                "LEFT JOIN tasks t ON t.change_id=c.change_id WHERE c.change_id=%s",
                (change_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
    owner = row["user_id"]
    if row.get("session_user_id") not in (None, owner):
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
    if _owner_tenant(ctx, owner) != ctx.principal.tenant_id:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
    if row["user_id"] != ctx.principal.user_id and not any(
        ctx.principal.has_role(role) for role in ("MANAGER", "EXECUTOR", "AUDITOR", "ADMIN")
    ):
        raise AppError(ErrorCode.FORBIDDEN, "change is outside authorized scope")
    if row["action"] != "replenishment":
        raise AppError(ErrorCode.INVALID_ARGUMENT, "only replenishment changes support replan comparison")
    return row


def _diff_state(old: dict[str, Any] | None, new: dict[str, Any] | None, *, sku_id: str) -> tuple[str, int, int, Any, Any, Any, Any, Any, Any]:
    old_qty = int((old or {}).get("qty") or 0)
    new_qty = int((new or {}).get("suggested_qty") or 0) if new else 0
    old_transport = (old or {}).get("transport")
    new_transport = (new or {}).get("transport") if new_qty > 0 else None
    old_arrival = (old or {}).get("arrival_date")
    new_arrival = (new or {}).get("arrival_date") if new_qty > 0 else None
    old_latest = (old or {}).get("latest_order_date")
    new_latest = (new or {}).get("latest_order_date") if new_qty > 0 else None
    if old is None:
        change = "ADDED" if new_qty > 0 else "UNCHANGED"
    elif new is None or new_qty <= 0:
        change = "REMOVED"
    else:
        comparable_old_latest = old_latest if old_latest is not None else new_latest
        changed = any([
            old_qty != new_qty,
            old_transport != new_transport,
            old_arrival != new_arrival,
            comparable_old_latest != new_latest,
        ])
        change = "CHANGED" if changed else "UNCHANGED"
    return change, old_qty, new_qty, old_transport, new_transport, old_arrival, new_arrival, old_latest, new_latest


def build_replan_diff(change_row: dict[str, Any], current_plan: dict[str, Any], *, now=None) -> dict[str, Any]:
    """Compare a frozen replenishment change payload against a freshly computed v5 plan."""
    payload = change_row.get("payload")
    if not isinstance(payload, dict):
        payload = parse_json(change_row.get("payload_json")) or {}
    old_lines = {str(line.get("sku_id")): line for line in payload.get("lines") or []}
    current_lines = {str(line.get("sku_id")): line for line in current_plan.get("lines") or []}
    ordered = list(old_lines) + sorted(
        sku for sku, line in current_lines.items()
        if sku not in old_lines and int(line.get("suggested_qty") or 0) > 0
    )
    lines: list[dict[str, Any]] = []
    any_changed = False
    for sku in ordered:
        change, old_qty, new_qty, old_transport, new_transport, old_arrival, new_arrival, old_latest, new_latest = (
            _diff_state(old_lines.get(sku), current_lines.get(sku), sku_id=sku)
        )
        if change != "UNCHANGED":
            any_changed = True
        lines.append({
            "sku_id": sku,
            "old_qty": old_qty,
            "new_qty": new_qty,
            "old_transport": old_transport,
            "new_transport": new_transport,
            "old_arrival_date": old_arrival,
            "new_arrival_date": new_arrival,
            "old_latest_order_date": old_latest,
            "new_latest_order_date": new_latest,
            "change": change,
        })

    old_info = {
        "plan_calc_id": payload.get("plan_calc_id"),
        "policy_version": payload.get("policy_version"),
        "snapshot_version": payload.get("snapshot_version"),
        "snapshot_hash": payload.get("snapshot_hash"),
        "as_of": payload.get("as_of"),
        "demand_valid_until": payload.get("demand_valid_until"),
        "status": change_row.get("status"),
    }
    current_info = {
        "plan_calc_id": current_plan.get("plan_calc_id"),
        "policy_version": current_plan.get("policy_version"),
        "snapshot_version": current_plan.get("snapshot_version"),
        "snapshot_hash": current_plan.get("snapshot_hash"),
        "as_of": current_plan.get("as_of"),
        "generated_at": current_plan.get("validity", {}).get("generated_at"),
    }
    source_changed = any([
        old_info["plan_calc_id"] != current_info["plan_calc_id"],
        old_info["policy_version"] != current_info["policy_version"],
        int(old_info["snapshot_version"] or 0) != int(current_info["snapshot_version"] or 0),
        old_info["snapshot_hash"] != current_info["snapshot_hash"],
    ])
    changed = bool(source_changed or any_changed)
    validity = derive_validity_fields(
        action="replenishment",
        change_status=change_row.get("status"),
        gate_status=change_row.get("gate_status"),
        expires_at=change_row.get("gate_expires_at") or change_row.get("expires_at"),
        apply_expires_at=change_row.get("apply_expires_at"),
        demand_valid_until=payload.get("demand_valid_until"),
        blocked_reason=change_row.get("blocked_reason"),
        now=now or now_db(),
    )
    if validity["validity_state"] != "VALID":
        reason = validity["expired_reason"]
    elif changed:
        reason = "REPLAN_REQUIRED"
    else:
        reason = "STILL_VALID"
    return {
        "compare_change_id": change_row["change_id"],
        "reason": reason,
        "old": old_info,
        "current": current_info,
        "changed": changed,
        "lines": lines,
    }
