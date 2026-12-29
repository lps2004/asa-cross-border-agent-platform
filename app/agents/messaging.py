# -*- coding: utf-8 -*-
"""M7 typed inter-agent collaboration messages.

Messages are the only allowed collaboration protocol: free-form instructions
are rejected. The whitelist keeps the legacy M3 deterministic message types and
adds M7 replan/conflict types.
"""
from __future__ import annotations

from typing import Any, Mapping

from app.domain.errors import AppError, ErrorCode

COLLAB_ROLES = frozenset({
    "coordinator", "evidence", "replenishment", "fulfillment", "voc", "contribution",
    "synthesis", "review",
})
ALLOWED_MESSAGE_TYPES = frozenset({
    # M3 deterministic collaboration types (kept for compatibility)
    "task_assignment", "task_skipped", "task_started", "evidence_ready",
    "proposal_ready", "review_request", "revision_submitted", "review_revise", "review_result",
    # M7 typed collaboration / replan types
    "evidence_share", "domain_result", "evidence_conflict", "replan_request", "replan_plan",
})
REQUIRED_FIELDS = frozenset({
    "analysis_id", "plan_version", "seq", "from_role", "to_role", "message_type", "payload",
})


def message_dedup_key(
    analysis_id: str, plan_version: int, seq: int, from_role: str, to_role: str, message_type: str,
) -> str:
    return f"{analysis_id}|{int(plan_version)}|{int(seq)}|{from_role}|{to_role}|{message_type}"[:160]


def validate_message(message: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(message, Mapping):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "collaboration message must be an object")
    keys = set(message)
    if keys != set(REQUIRED_FIELDS):
        missing = sorted(REQUIRED_FIELDS - keys)
        extra = sorted(keys - REQUIRED_FIELDS)
        raise AppError(
            ErrorCode.INVALID_ARGUMENT,
            f"collaboration message fields mismatch (missing={missing}, extra={extra})",
        )
    if not isinstance(message["analysis_id"], str) or not message["analysis_id"].strip():
        raise AppError(ErrorCode.INVALID_ARGUMENT, "analysis_id is required")
    plan_version = message["plan_version"]
    if not isinstance(plan_version, int) or not 1 <= plan_version <= 2:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "plan_version must be 1 or 2")
    seq = message["seq"]
    if not isinstance(seq, int) or seq < 1:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "seq must be >= 1")
    from_role, to_role = message["from_role"], message["to_role"]
    if from_role not in COLLAB_ROLES or to_role not in COLLAB_ROLES:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "unknown collaboration role")
    message_type = message["message_type"]
    if message_type not in ALLOWED_MESSAGE_TYPES:
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"unknown collaboration message type: {message_type}")
    if not isinstance(message["payload"], dict):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "message payload must be an object")
    # only A01 coordinator may assign tasks / replan; review may only report review outcomes
    if message_type in {"task_assignment", "task_skipped", "replan_request", "replan_plan"} and from_role != "coordinator":
        raise AppError(ErrorCode.ROLE_VIOLATION, f"only coordinator may send {message_type}")
    if message_type in {"review_request", "review_result", "review_revise"} and from_role not in {"synthesis", "review"}:
        raise AppError(ErrorCode.ROLE_VIOLATION, f"invalid sender for {message_type}")
    return dict(message)