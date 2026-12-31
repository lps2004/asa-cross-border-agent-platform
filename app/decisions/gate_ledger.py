# -*- coding: utf-8 -*-
"""Control-plane ledger helpers shared by stage / gate / execution services.

All timing is local naive datetime (matching asa_control DATETIME columns and
the frozen fixture as_of=2026-12-28T12:00:00+08:00). Callers may inject `now`
for deterministic expiry tests.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.infrastructure.util import canonical_json, now_db


def as_json_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return canonical_json(value)


def parse_json(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        import json

        return json.loads(value)
    return value


def emit_event(cur, run_id: str, session_id: str, kind: str, payload: dict[str, Any], now: datetime) -> int:
    """Append one ordered event for a run (append-only table)."""
    cur.execute("SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE run_id=%s", (run_id,))
    row = cur.fetchone()
    seq = int(row["max_seq"] if isinstance(row, dict) else row[0]) + 1
    cur.execute(
        "INSERT INTO events (run_id, session_id, seq, at, kind, payload_json) VALUES (%s,%s,%s,%s,%s,%s)",
        (run_id, session_id, seq, now, kind, canonical_json(payload)),
    )
    return seq


def audit_control(
    cur,
    *,
    at: datetime,
    actor: str,
    actor_role: str | None,
    action: str,
    target: str | None,
    run_id: str | None = None,
    change_id: str | None = None,
    result: str,
    error_code: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append one control-plane audit row (column is actor_role, no trace_id)."""
    cur.execute(
        "INSERT INTO audit_log (at, actor, actor_role, action, target, run_id, change_id, result, "
        " error_code, detail_json) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            at, actor[:32], (actor_role or None), action[:48], (target or None), run_id, change_id,
            result[:24], error_code, canonical_json(detail) if detail is not None else None,
        ),
    )


def _iso(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt is not None else None


def expire_due_cur(cur, now: datetime) -> list[str]:
    """T10 lazy expiry using an existing cursor (caller owns commit).

    Pending gates past expires_at -> EXPIRED/timeout_job; changes PENDING_GATE
    -> EXPIRED; tasks -> BLOCKED/GATE_EXPIRED; waiting runs with no pending
    gate left -> EXPIRED. Approved changes past apply_expires_at -> EXPIRED.
    """
    expired: list[str] = []

    # v5 replenishment demand validity: only expire here when the demand deadline is
    # the earliest effective deadline; otherwise let gate/apply window expiry below
    # preserve its more specific reason (GATE_EXPIRED / APPROVAL_APPLY_EXPIRED).
    cur.execute(
        "SELECT c.change_id, c.run_id, c.session_id, c.status AS change_status, c.demand_valid_until, "
        " g.gate_id, g.kind, g.status AS gate_status, g.consumer_generation, g.expires_at AS gate_expires_at "
        "FROM changes c LEFT JOIN gates g ON g.change_id=c.change_id "
        "WHERE c.demand_valid_until IS NOT NULL AND c.demand_valid_until <= %s "
        "  AND ( "
        "    (c.status='PENDING_GATE' AND (g.expires_at IS NULL OR c.demand_valid_until <= g.expires_at)) "
        "    OR (c.status='APPROVED' AND (c.apply_expires_at IS NULL OR c.demand_valid_until <= c.apply_expires_at)) "
        "  ) "
        "ORDER BY c.demand_valid_until, c.change_id",
        (now,),
    )
    demand_expired = list(cur.fetchall())
    for row in demand_expired:
        change_id = row["change_id"]
        run_id = row["run_id"]
        session_id = row["session_id"]
        change_status = row["change_status"]
        if change_status == "PENDING_GATE" and row.get("gate_id"):
            gate_id = row["gate_id"]
            kind = row["kind"]
            gen = row["consumer_generation"]
            cur.execute(
                "UPDATE gates SET status='EXPIRED', decided_via='timeout_job' "
                "WHERE gate_id=%s AND status='PENDING'",
                (gate_id,),
            )
            cur.execute(
                "UPDATE changes SET status='EXPIRED', updated_at=%s "
                "WHERE change_id=%s AND status='PENDING_GATE'",
                (now, change_id),
            )
            cur.execute(
                "UPDATE tasks SET status='BLOCKED', blocked_reason='PROPOSAL_EXPIRED', updated_at=%s "
                "WHERE change_id=%s AND status='WAITING_GATE'",
                (now, change_id),
            )
            emit_event(
                cur, run_id, session_id, "gate.decided",
                {
                    "gate_id": gate_id, "change_id": change_id, "kind": kind,
                    "status": "EXPIRED", "decision": None, "decided_via": "timeout_job",
                    "consumer_generation": int(gen),
                },
                now,
            )
            emit_event(
                cur, run_id, session_id, "change.expired",
                {"change_id": change_id, "reason": "PROPOSAL_EXPIRED"},
                now,
            )
            audit_control(
                cur, at=now, actor="timeout_job", actor_role=None, action="gate.expire",
                target=gate_id, run_id=run_id, change_id=change_id, result="EXPIRED",
                error_code="PROPOSAL_EXPIRED",
                detail={"gate_kind": kind, "reason": "proposal_ttl", "demand_valid_until": _iso(row["demand_valid_until"])},
            )
            cur.execute(
                "SELECT COUNT(*) AS c FROM gates g JOIN changes c2 ON c2.change_id=g.change_id "
                "WHERE c2.run_id=%s AND g.status='PENDING'",
                (run_id,),
            )
            remaining = cur.fetchone()
            remaining_count = int(remaining["c"] if isinstance(remaining, dict) else remaining[0])
            if remaining_count == 0:
                cur.execute(
                    "UPDATE runs SET status='EXPIRED', active=0, error_code='PROPOSAL_EXPIRED', "
                    " updated_at=%s, ended_at=%s "
                    "WHERE run_id=%s AND status IN ('REQUIRES_APPROVAL','REQUIRES_CONFIRMATION')",
                    (now, now, run_id),
                )
        else:
            cur.execute(
                "UPDATE changes SET status='EXPIRED', updated_at=%s WHERE change_id=%s AND status='APPROVED'",
                (now, change_id),
            )
            cur.execute(
                "UPDATE tasks SET status='BLOCKED', blocked_reason='PROPOSAL_EXPIRED', updated_at=%s "
                "WHERE change_id=%s AND status='READY'",
                (now, change_id),
            )
            emit_event(
                cur, run_id, session_id, "change.expired",
                {"change_id": change_id, "reason": "PROPOSAL_EXPIRED"},
                now,
            )
            audit_control(
                cur, at=now, actor="timeout_job", actor_role=None, action="change.expire",
                target=change_id, run_id=run_id, change_id=change_id, result="EXPIRED",
                error_code="PROPOSAL_EXPIRED",
                detail={"reason": "proposal_ttl", "demand_valid_until": _iso(row["demand_valid_until"])},
            )
        expired.append(change_id)

    cur.execute(
        "SELECT gate_id, change_id, kind, consumer_generation FROM gates "
        "WHERE status='PENDING' AND expires_at <= %s ORDER BY created_at, gate_id",
        (now,),
    )
    pending_expired = list(cur.fetchall())
    for g in pending_expired:
        gate_id = g["gate_id"] if isinstance(g, dict) else g[0]
        change_id = g["change_id"] if isinstance(g, dict) else g[1]
        kind = g["kind"] if isinstance(g, dict) else g[2]
        gen = g["consumer_generation"] if isinstance(g, dict) else g[3]
        cur.execute(
            "UPDATE gates SET status='EXPIRED', decided_via='timeout_job' "
            "WHERE gate_id=%s AND status='PENDING'",
            (gate_id,),
        )
        cur.execute(
            "UPDATE changes SET status='EXPIRED', updated_at=%s "
            "WHERE change_id=%s AND status='PENDING_GATE'",
            (now, change_id),
        )
        cur.execute(
            "UPDATE tasks SET status='BLOCKED', blocked_reason='GATE_EXPIRED', updated_at=%s "
            "WHERE change_id=%s AND status='WAITING_GATE'",
            (now, change_id),
        )
        cur.execute(
            "SELECT c.run_id, c.session_id, c.user_id, c.status, r.consumer_generation "
            "FROM changes c JOIN runs r ON r.run_id=c.run_id WHERE c.change_id=%s",
            (change_id,),
        )
        ch = cur.fetchone()
        if ch:
            run_id = ch["run_id"]
            session_id = ch["session_id"]
            emit_event(
                cur, run_id, session_id, "gate.decided",
                {
                    "gate_id": gate_id, "change_id": change_id, "kind": kind,
                    "status": "EXPIRED", "decision": None, "decided_via": "timeout_job",
                    "consumer_generation": int(gen),
                },
                now,
            )
            emit_event(
                cur, run_id, session_id, "change.expired",
                {"change_id": change_id, "reason": "GATE_EXPIRED"},
                now,
            )
            audit_control(
                cur, at=now, actor="timeout_job", actor_role=None, action="gate.expire",
                target=gate_id, run_id=run_id, change_id=change_id, result="EXPIRED",
                error_code="GATE_EXPIRED", detail={"gate_kind": kind},
            )
            # Only terminate the waiting run when no other pending gate remains.
            cur.execute(
                "SELECT COUNT(*) AS c FROM gates g JOIN changes c2 ON c2.change_id=g.change_id "
                "WHERE c2.run_id=%s AND g.status='PENDING'",
                (run_id,),
            )
            remaining = cur.fetchone()
            remaining_count = int(remaining["c"] if isinstance(remaining, dict) else remaining[0])
            if remaining_count == 0:
                cur.execute(
                    "UPDATE runs SET status='EXPIRED', active=0, error_code='GATE_EXPIRED', "
                    " updated_at=%s, ended_at=%s "
                    "WHERE run_id=%s AND status IN ('REQUIRES_APPROVAL','REQUIRES_CONFIRMATION')",
                    (now, now, run_id),
                )
        expired.append(change_id)

    # Approved changes whose 15-minute apply window elapsed.
    cur.execute(
        "SELECT c.change_id, c.run_id, c.session_id FROM changes c "
        "WHERE c.status='APPROVED' AND c.apply_expires_at IS NOT NULL AND c.apply_expires_at <= %s",
        (now,),
    )
    apply_expired = list(cur.fetchall())
    for row in apply_expired:
        change_id = row["change_id"] if isinstance(row, dict) else row[0]
        run_id = row["run_id"] if isinstance(row, dict) else row[1]
        session_id = row["session_id"] if isinstance(row, dict) else row[2]
        cur.execute(
            "UPDATE changes SET status='EXPIRED', updated_at=%s WHERE change_id=%s AND status='APPROVED'",
            (now, change_id),
        )
        cur.execute(
            "UPDATE tasks SET status='BLOCKED', blocked_reason='APPLY_EXPIRED', updated_at=%s "
            "WHERE change_id=%s AND status='READY'",
            (now, change_id),
        )
        emit_event(
            cur, run_id, session_id, "change.expired",
            {"change_id": change_id, "reason": "APPROVAL_APPLY_EXPIRED"},
            now,
        )
        audit_control(
            cur, at=now, actor="timeout_job", actor_role=None, action="change.expire",
            target=change_id, run_id=run_id, change_id=change_id, result="EXPIRED",
            error_code="APPROVAL_APPLY_EXPIRED", detail={"reason": "apply_window"},
        )
        expired.append(change_id)

    return expired


def default_now(now: datetime | None = None) -> datetime:
    if now is None:
        return now_db()
    if now.tzinfo is not None:
        return now.replace(tzinfo=None)
    return now


def apply_deadline(now: datetime, minutes: int = 15) -> datetime:
    return now + timedelta(minutes=int(minutes))
