# -*- coding: utf-8 -*-
"""Shared validity presentation for replenishment changes (v5 demand validity)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.infrastructure.util import now_db

_REPLAN_REASONS = {"REPLAN_REQUIRED", "SNAPSHOT_CHANGED", "APPROVAL_MISMATCH", "SUPERSEDED_BY_SNAPSHOT"}


def coerce_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is not None else value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed
    return None


def coerce_now(value: Any = None) -> datetime:
    dt = coerce_dt(value)
    return dt if dt is not None else now_db()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def derive_validity_fields(
    *,
    action: str | None,
    change_status: str | None,
    gate_status: str | None,
    expires_at: Any = None,
    apply_expires_at: Any = None,
    demand_valid_until: Any = None,
    blocked_reason: str | None = None,
    now: Any = None,
) -> dict[str, Any]:
    """Compute effective deadline and read-time validity for an approval/change item.

    Backend deadlines are authoritative; this only shapes read models and lazily
    shows an expired state before the next decide/apply writes it to the ledger.
    """
    now_dt = coerce_now(now)
    gate_dt = coerce_dt(expires_at)
    apply_dt = coerce_dt(apply_expires_at)
    demand_dt = coerce_dt(demand_valid_until) if action == "replenishment" else None

    candidates = [d for d in (gate_dt, apply_dt if gate_status == "APPROVED" else None, demand_dt) if d is not None]
    effective = min(candidates) if candidates else None

    if action != "replenishment":
        # Non-replenishment changes keep their legacy presentation (approval/apply windows only).
        return {
            "demand_valid_until": None,
            "effective_deadline": _iso(effective),
            "validity_state": "VALID",
            "expired_reason": None,
            "replan_available": False,
        }

    state = "VALID"
    reason: str | None = None
    if change_status == "EXPIRED":
        if blocked_reason in _REPLAN_REASONS:
            state = "REPLAN_REQUIRED"
            reason = "REPLAN_REQUIRED"
        else:
            state = "EXPIRED"
            if blocked_reason == "PROPOSAL_EXPIRED":
                reason = "PROPOSAL_EXPIRED"
            elif blocked_reason == "APPLY_EXPIRED":
                reason = "APPLY_EXPIRED"
            elif blocked_reason:
                reason = blocked_reason
            elif gate_status == "APPROVED":
                reason = "APPLY_EXPIRED"
            else:
                reason = "GATE_EXPIRED"
    elif (
        action == "replenishment"
        and demand_dt is not None
        and change_status in {"PENDING_GATE", "APPROVED"}
        and demand_dt <= now_dt
    ):
        state = "EXPIRED"
        reason = "PROPOSAL_EXPIRED"

    return {
        "demand_valid_until": _iso(demand_dt),
        "effective_deadline": _iso(effective),
        "validity_state": state,
        "expired_reason": reason,
        "replan_available": bool(action == "replenishment" and state in {"EXPIRED", "REPLAN_REQUIRED"}),
    }
