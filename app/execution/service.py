# -*- coding: utf-8 -*-
"""M4 ExecutionService (X01 executor path).

Guarantees:
* control-plane `EXECUTING` intent is committed BEFORE the domain call;
* one domain write per change (idempotency key = change_id, at most one resend);
* FAILED only for definite domain rejection; timeout/transport errors are UNKNOWN
  and can only be resolved by querying the authoritative domain receipt;
* approval expiry, write pause, generation fencing and startup recovery.
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any

from app.decisions.gate_ledger import (
    audit_control,
    default_now,
    emit_event,
    expire_due_cur,
    parse_json,
)
from app.domain.errors import AppError, ErrorCode
from app.execution.contracts import (
    ACTION_KIND,
    TRANSIENT_CODES,
    WRITE_ACTIONS,
    effective_payload,
    payment_error as _payment_error,
)
from app.execution.lifecycle import ExecutionLifecycleMixin
from app.execution.presentation import summarize_action_payload
from app.execution.validity import derive_validity_fields
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, sha256_hex
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService


class ExecutionService(ExecutionLifecycleMixin):
    def __init__(
        self,
        control_database: str | None = None,
        *,
        supply: SupplyService | None = None,
        trade: TradeService | None = None,
        crm: CrmTicketService | None = None,
    ) -> None:
        self.control_database = control_database
        self.supply = supply or SupplyService()
        self.trade = trade or TradeService()
        self.crm = crm or CrmTicketService()
        if control_database and control_database.endswith("_test"):
            from scripts import _env

            topo = _env.schema_topology()
            if supply is None:
                self.supply = SupplyService(database=topo["supply"]["test_name"])
            if trade is None:
                self.trade = TradeService(database=topo["trade"]["test_name"])

    def _connect(self, autocommit: bool = True):
        return business_connect("control", self.control_database, autocommit=autocommit, dict_cursor=True)

    @staticmethod
    def _paused(write_paused: bool | None) -> bool:
        if write_paused is not None:
            return bool(write_paused)
        return os.environ.get("ASA_WRITE_PAUSED") == "1"

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _effective_payload(change: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
        return effective_payload(change, gate)

    def _execute_domain(
        self, action: str, change_id: str, payload: dict[str, Any], operator: str, now: datetime,
    ) -> dict[str, Any]:
        if action == "replenishment":
            return self.supply.execute_replenishment(change_id, payload, operator=operator, now=now)
        if action == "refund":
            return self.trade.execute_refund(change_id, payload, operator=operator, now=now)
        if action == "address_change":
            return self.trade.execute_address_change(change_id, payload, operator=operator, now=now)
        if action == "internal_ticket":
            return self.crm.execute_ticket(change_id, payload, operator=operator, now=now)
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported action: {action}")

    def _query_domain_receipt(self, action: str, change_id: str) -> dict[str, Any] | None:
        if action == "replenishment":
            receipt = self.supply.get_replenishment_receipt(change_id)
        elif action in {"refund", "address_change"}:
            receipt = self.trade.get_trade_receipt(change_id)
        elif action == "internal_ticket":
            receipt = self.crm.get_receipt(change_id)
        else:
            return None
        if receipt is None:
            return None
        # Metadata added by the domain receipt getter must not leak into the
        # control-plane receipt copy (reconcile compares both JSON documents).
        return {k: v for k, v in receipt.items() if not str(k).startswith("_")}

    def _ensure_handoff(
        self, change_id: str, *, reason: str, summary: str, now: datetime,
    ) -> str:
        ticket_no = make_id("HT-", change_id, reason)
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT ticket_no FROM handoff_tickets WHERE ticket_no=%s", (ticket_no,))
                if cur.fetchone() is None:
                    cur.execute("SELECT session_id, run_id, user_id FROM changes WHERE change_id=%s", (change_id,))
                    ch = cur.fetchone()
                    if ch is None:
                        conn.rollback()
                        return ticket_no
                    cur.execute(
                        "INSERT INTO handoff_tickets (ticket_no, session_id, run_id, user_id, reason, "
                        " summary, change_id, status, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,'OPEN',%s)",
                        (
                            ticket_no, ch["session_id"], ch["run_id"], ch["user_id"], reason,
                            summary[:500], change_id, now,
                        ),
                    )
                    audit_control(
                        cur, at=now, actor="execution_service", actor_role=None,
                        action="handoff.create", target=ticket_no, run_id=ch["run_id"],
                        change_id=change_id, result="OPEN", detail={"reason": reason, "summary": summary[:200]},
                    )
                    if ch.get("run_id"):
                        emit_event(
                            cur, ch["run_id"], ch["session_id"], "handoff.created",
                            {"ticket_no": ticket_no, "change_id": change_id, "reason": reason},
                            now,
                        )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return ticket_no

    def _mark_success(
        self, change_id: str, receipt: dict[str, Any], now: datetime, *,
        resolved_from_unknown: bool = False,
    ) -> dict[str, Any]:
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT e.*, c.run_id, c.session_id, c.user_id, c.action, c.amount_cents, c.payload_hash, "
                    " t.task_id FROM executions e JOIN changes c ON c.change_id=e.change_id "
                    " JOIN tasks t ON t.change_id=c.change_id WHERE e.change_id=%s FOR UPDATE",
                    (change_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "execution not found")
                if row["state"] == "SUCCEEDED":
                    existing = parse_json(row["receipt_json"])
                    conn.commit()
                    return self._outcome(row, existing, reused=True)
                cur.execute(
                    "UPDATE executions SET state='SUCCEEDED', receipt_json=%s, error_code=NULL, "
                    " last_checked_at=%s, updated_at=%s WHERE change_id=%s",
                    (canonical_json(receipt), now, now, change_id),
                )
                cur.execute(
                    "UPDATE changes SET status='APPLIED', updated_at=%s WHERE change_id=%s",
                    (now, change_id),
                )
                cur.execute(
                    "UPDATE attempts SET status='COMPLETED', ended_at=%s, error_code=NULL "
                    "WHERE execution_id=%s AND status='RUNNING'",
                    (now, row["execution_id"]),
                )
                cur.execute(
                    "UPDATE tasks SET status='COMPLETED', blocked_reason=NULL, updated_at=%s "
                    "WHERE task_id=%s",
                    (now, row["task_id"]),
                )
                summary = {
                    "state": "SUCCEEDED",
                    "write_actions": receipt.get("write_actions", WRITE_ACTIONS.get(row["action"], [])),
                    "amount_cents": receipt.get("amount_cents", receipt.get("total_amount_cents")),
                    "receipt_hash": sha256_hex(canonical_json(receipt)),
                }
                emit_event(
                    cur, row["run_id"], row["session_id"], "execution.succeeded",
                    {"change_id": change_id, "execution_id": row["execution_id"], **summary},
                    now,
                )
                audit_control(
                    cur, at=now, actor="execution_service", actor_role="X01",
                    action="execution.succeed", target=change_id, run_id=row["run_id"],
                    change_id=change_id, result="SUCCEEDED", detail=summary,
                )
                from app.infrastructure.outbox import enqueue_event, resolve_outbox_scope

                outbox_tenant, outbox_env = resolve_outbox_scope(self.control_database, row["user_id"])
                enqueue_event(
                    cur, tenant_id=outbox_tenant, env_id=outbox_env, event_type="execution.succeeded",
                    aggregate_type="execution", aggregate_id=change_id,
                    payload={
                        "change_id": change_id, "execution_id": row["execution_id"],
                        "run_id": row["run_id"], "action": row["action"], **summary,
                    },
                    now=now,
                )
                cur.execute(
                    "SELECT e.*, c.run_id, c.session_id, c.action, c.amount_cents, c.payload_hash, "
                    " t.task_id FROM executions e JOIN changes c ON c.change_id=e.change_id "
                    " JOIN tasks t ON t.change_id=c.change_id WHERE e.change_id=%s",
                    (change_id,),
                )
                updated = cur.fetchone()
            conn.commit()
            outcome = self._outcome(updated, receipt, reused=False)
            outcome["resolved_from_unknown"] = bool(resolved_from_unknown)
            return outcome
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _mark_unknown(
        self, change_id: str, error_code: str, now: datetime, *, prewrite: bool,
    ) -> dict[str, Any]:
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT e.*, c.run_id, c.session_id, c.action, c.amount_cents, c.payload_hash, "
                    " t.task_id FROM executions e JOIN changes c ON c.change_id=e.change_id "
                    " JOIN tasks t ON t.change_id=c.change_id WHERE e.change_id=%s FOR UPDATE",
                    (change_id,),
                )
                row = cur.fetchone()
                cur.execute(
                    "UPDATE executions SET state='UNKNOWN', error_code=%s, last_checked_at=%s, "
                    " updated_at=%s WHERE change_id=%s",
                    (error_code[:48], now, now, change_id),
                )
                emit_event(
                    cur, row["run_id"], row["session_id"], "execution.unknown",
                    {
                        "change_id": change_id, "execution_id": row["execution_id"],
                        "error_code": error_code, "prewrite": bool(prewrite),
                    },
                    now,
                )
                audit_control(
                    cur, at=now, actor="execution_service", actor_role="X01",
                    action="execution.unknown", target=change_id, run_id=row["run_id"],
                    change_id=change_id, result="UNKNOWN", error_code=error_code,
                    detail={"prewrite": bool(prewrite)},
                )
                cur.execute("SELECT session_id, run_id, user_id FROM changes WHERE change_id=%s", (change_id,))
                ch = cur.fetchone()
                ticket_no = make_id("HT-", change_id, "unknown_execution")
                cur.execute("SELECT ticket_no FROM handoff_tickets WHERE ticket_no=%s", (ticket_no,))
                if cur.fetchone() is None:
                    cur.execute(
                        "INSERT INTO handoff_tickets (ticket_no, session_id, run_id, user_id, reason, "
                        " summary, change_id, status, created_at) VALUES (%s,%s,%s,%s,'unknown_execution',%s,%s,'OPEN',%s)",
                        (
                            ticket_no, ch["session_id"], ch["run_id"], ch["user_id"],
                            f"execution UNKNOWN for {change_id}; only receipt query allowed", change_id, now,
                        ),
                    )
                cur.execute(
                    "SELECT e.*, c.run_id, c.session_id, c.action, c.amount_cents, c.payload_hash, "
                    " t.task_id FROM executions e JOIN changes c ON c.change_id=e.change_id "
                    " JOIN tasks t ON t.change_id=c.change_id WHERE e.change_id=%s",
                    (change_id,),
                )
                updated = cur.fetchone()
            conn.commit()
            outcome = self._outcome(updated, None, reused=False)
            outcome["handoff_ticket_no"] = ticket_no
            return outcome
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _mark_failed(self, change_id: str, error_code: str, message: str, now: datetime) -> None:
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT e.*, c.run_id, c.session_id, c.user_id, c.action, c.amount_cents, c.payload_hash, "
                    " t.task_id FROM executions e JOIN changes c ON c.change_id=e.change_id "
                    " JOIN tasks t ON t.change_id=c.change_id WHERE e.change_id IS NOT NULL "
                    " AND e.change_id=%s FOR UPDATE",
                    (change_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return
                if row["state"] in {"UNKNOWN", "SUCCEEDED"}:
                    # UNKNOWN must never become FAILED; SUCCEEDED is immutable.
                    return
                cur.execute(
                    "UPDATE executions SET state='FAILED', error_code=%s, updated_at=%s WHERE change_id=%s",
                    (error_code[:48], now, change_id),
                )
                cur.execute(
                    "UPDATE changes SET status='FAILED', updated_at=%s WHERE change_id=%s",
                    (now, change_id),
                )
                cur.execute(
                    "UPDATE attempts SET status='FAILED', error_code=%s, ended_at=%s "
                    "WHERE execution_id=%s AND status='RUNNING'",
                    (error_code[:48], now, row["execution_id"]),
                )
                cur.execute(
                    "UPDATE tasks SET status='FAILED', blocked_reason=NULL, updated_at=%s WHERE task_id=%s",
                    (now, row["task_id"]),
                )
                emit_event(
                    cur, row["run_id"], row["session_id"], "execution.failed",
                    {"change_id": change_id, "execution_id": row["execution_id"],
                     "error_code": error_code, "message": message[:200]},
                    now,
                )
                audit_control(
                    cur, at=now, actor="execution_service", actor_role="X01",
                    action="execution.fail", target=change_id, run_id=row["run_id"],
                    change_id=change_id, result="FAILED", error_code=error_code,
                    detail={"message": message[:200]},
                )
                from app.infrastructure.outbox import enqueue_event, resolve_outbox_scope

                outbox_tenant, outbox_env = resolve_outbox_scope(self.control_database, row["user_id"])
                enqueue_event(
                    cur, tenant_id=outbox_tenant, env_id=outbox_env, event_type="execution.failed",
                    aggregate_type="execution", aggregate_id=change_id,
                    payload={
                        "change_id": change_id, "execution_id": row["execution_id"],
                        "run_id": row["run_id"], "action": row["action"],
                        "error_code": error_code, "message": message[:200],
                    },
                    now=now,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _outcome(
        row: dict[str, Any], receipt: dict[str, Any] | None, *, reused: bool,
        resolved_from_unknown: bool = False,
    ) -> dict[str, Any]:
        return {
            "change_id": row["change_id"],
            "execution_id": row["execution_id"],
            "task_id": row["task_id"],
            "idempotency_key": row["idempotency_key"],
            "state": row["state"],
            "verify_state": row["verify_state"],
            "attempts": int(row["attempts"]),
            "resend_count": int(row["resend_count"]),
            "error_code": row["error_code"],
            "receipt": receipt if receipt is not None else (
                parse_json(row.get("receipt_json")) if row.get("receipt_json") else None
            ),
            "reused": reused,
            "resolved_from_unknown": resolved_from_unknown,
        }

    def _read_execution(self, cur, change_id: str) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        cur.execute("SELECT * FROM changes WHERE change_id=%s", (change_id,))
        change = cur.fetchone()
        if change is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
        cur.execute("SELECT * FROM gates WHERE change_id=%s", (change_id,))
        gate = cur.fetchone()
        cur.execute(
            "SELECT e.*, t.task_id AS t_task_id FROM executions e "
            "LEFT JOIN tasks t ON t.change_id=e.change_id WHERE e.change_id=%s",
            (change_id,),
        )
        execution = cur.fetchone()
        return change, gate, execution

    # ----------------------------------------------------------------- apply
    def apply_change(
        self,
        change_id: str,
        *,
        actor_role: str = "X01",
        consumer_generation: int | None = None,
        idempotency_key: str | None = None,
        now: datetime | None = None,
        fault: str | None = None,
        write_paused: bool | None = None,
    ) -> dict[str, Any]:
        if str(actor_role or "").upper() != "X01":
            raise AppError(ErrorCode.ROLE_VIOLATION, "only executor X01 may apply changes")
        if idempotency_key is not None and idempotency_key != change_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "idempotency_key must equal change_id")
        now = default_now(now)

        conn = self._connect(autocommit=False)
        existing_state: str | None = None
        try:
            with conn.cursor() as cur:
                expire_due_cur(cur, now)
                # Persist lazy expiry even when the following validation rejects.
                conn.commit()
                change, gate, execution = self._read_execution(cur, change_id)
                if execution is not None:
                    existing_state = execution["state"]
                    if existing_state in {"SUCCEEDED", "UNKNOWN", "EXECUTING"}:
                        conn.commit()
                        if existing_state == "SUCCEEDED":
                            return self._outcome(
                                execution, parse_json(execution["receipt_json"]), reused=True,
                            )
                        if existing_state == "EXECUTING":
                            # Another apply call owns the in-flight domain write. Do not
                            # poll/expire it here: a receipt may not exist yet and polling
                            # would mark the live execution UNKNOWN. Return the current
                            # in-progress snapshot; callers can poll receipt explicitly.
                            return self._outcome(execution, None, reused=True)
                        # NEVER resend from apply; only receipt query.
                        allow_resend = False
                    else:
                        conn.commit()
                        raise _payment_error(execution["error_code"], "change execution failed")
                else:
                    if change["status"] == "PENDING_GATE":
                        raise AppError(ErrorCode.GATE_NOT_APPROVED, "change is still waiting for gate approval")
                    if change["status"] == "EXPIRED":
                        cur.execute("SELECT blocked_reason FROM tasks WHERE change_id=%s", (change_id,))
                        task_row = cur.fetchone()
                        blocked = str(task_row["blocked_reason"] or "") if task_row else ""
                        if blocked == "PROPOSAL_EXPIRED":
                            raise AppError(ErrorCode.PLAN_EXPIRED, "replenishment demand validity expired; replan required")
                        if blocked == "REPLAN_REQUIRED":
                            raise AppError(ErrorCode.REPLAN_REQUIRED, "replenishment plan is stale; replan required")
                        if gate is not None and gate["status"] == "APPROVED":
                            raise AppError(ErrorCode.APPROVAL_APPLY_EXPIRED, "15-minute apply window expired")
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "change expired before approval")
                    if change["status"] != "APPROVED":
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, f"change status {change['status']} cannot apply")
                    if gate is None or gate["status"] != "APPROVED":
                        raise AppError(ErrorCode.GATE_NOT_APPROVED, "gate is not APPROVED")
                    if self._paused(write_paused):
                        raise AppError(ErrorCode.WRITE_PAUSED, "writes are paused; only receipt query is allowed")
                    cur.execute("SELECT * FROM runs WHERE run_id=%s", (change["run_id"],))
                    run = cur.fetchone()
                    if run is None or run["status"] != "IN_PROGRESS":
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "run is not IN_PROGRESS")
                    if consumer_generation is not None and int(consumer_generation) != int(run["consumer_generation"]):
                        raise AppError(
                            ErrorCode.CONSUMER_FENCED,
                            f"run generation {run['consumer_generation']} fenced caller {consumer_generation}",
                        )
                    cur.execute(
                        "SELECT 1 FROM issued_ids WHERE session_id=%s AND id_type='change_id' AND value=%s",
                        (change["session_id"], change_id),
                    )
                    if cur.fetchone() is None:
                        raise AppError(ErrorCode.ID_NOT_ISSUED, "change_id was not issued to this session")
                    cur.execute(
                        "SELECT task_id, status FROM tasks WHERE change_id=%s FOR UPDATE",
                        (change_id,),
                    )
                    task = cur.fetchone()
                    if task is None or task["status"] != "READY":
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "task is not READY")

                    try:
                        effective_payload = self._effective_payload(change, gate)
                    except AppError:
                        conn.rollback()
                        raise

                    if change["action"] == "replenishment":
                        try:
                            self.supply.check_replenishment_current(effective_payload, now=now)
                        except AppError as preflight_err:
                            if preflight_err.code != ErrorCode.REPLAN_REQUIRED:
                                raise
                            cur.execute(
                                "UPDATE changes SET status='EXPIRED', updated_at=%s "
                                "WHERE change_id=%s AND status='APPROVED'",
                                (now, change_id),
                            )
                            cur.execute(
                                "UPDATE tasks SET status='BLOCKED', blocked_reason='REPLAN_REQUIRED', "
                                " updated_at=%s WHERE change_id=%s AND status='READY'",
                                (now, change_id),
                            )
                            emit_event(
                                cur, change["run_id"], change["session_id"], "change.expired",
                                {"change_id": change_id, "reason": "REPLAN_REQUIRED"},
                                now,
                            )
                            audit_control(
                                cur, at=now, actor="replan_guard", actor_role=None, action="change.expire",
                                target=change_id, run_id=change["run_id"], change_id=change_id,
                                result="EXPIRED", error_code="REPLAN_REQUIRED",
                                detail={"reason": "SUPERSEDED_BY_SNAPSHOT", "message": str(preflight_err)[:200]},
                            )
                            conn.commit()
                            raise

                    execution_id = make_id("EXE-", change_id, "exec")
                    attempt_id = make_id("ATT-", change_id, "attempt", time.time_ns())
                    cur.execute(
                        "UPDATE changes SET status='APPLYING', updated_at=%s "
                        "WHERE change_id=%s AND status='APPROVED'",
                        (now, change_id),
                    )
                    if cur.rowcount != 1:
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "change apply lost race")
                    cur.execute(
                        "INSERT INTO executions (execution_id, change_id, task_id, idempotency_key, "
                        " state, attempts, resend_count, verify_state, created_at, updated_at) "
                        "VALUES (%s,%s,%s,%s,'EXECUTING',1,0,'PENDING',%s,%s)",
                        (execution_id, change_id, task["task_id"], change_id, now, now),
                    )
                    cur.execute(
                        "INSERT INTO attempts (attempt_id, task_id, retry_of, failure_count, status, "
                        " execution_id, started_at) VALUES (%s,%s,NULL,0,'RUNNING',%s,%s)",
                        (attempt_id, task["task_id"], execution_id, now),
                    )
                    cur.execute(
                        "UPDATE tasks SET status='RUNNING', blocked_reason=NULL, current_attempt_id=%s, "
                        " updated_at=%s WHERE task_id=%s AND status='READY'",
                        (attempt_id, now, task["task_id"]),
                    )
                    emit_event(
                        cur, change["run_id"], change["session_id"], "execution.started",
                        {
                            "change_id": change_id, "execution_id": execution_id,
                            "action": change["action"], "payload_hash": change["payload_hash"],
                        },
                        now,
                    )
                    audit_control(
                        cur, at=now, actor="X01", actor_role="X01", action="execution.apply",
                        target=change_id, run_id=change["run_id"], change_id=change_id,
                        result="STARTED", detail={
                            "execution_id": execution_id, "action": change["action"],
                            "write_actions": WRITE_ACTIONS[change["action"]],
                        },
                    )
                    action = change["action"]
                    run_id = change["run_id"]
                    session_id = change["session_id"]
                    change_payload_for_call = effective_payload
                    connected_execution = {
                        "change_id": change_id, "execution_id": execution_id,
                        "task_id": task["task_id"], "idempotency_key": change_id,
                        "state": "EXECUTING", "verify_state": "PENDING", "attempts": 1,
                        "resend_count": 0, "error_code": None, "receipt_json": None,
                    }
            conn.commit()
        except AppError:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        if execution is not None and existing_state == "UNKNOWN":
            return self.poll_receipt(change_id, allow_resend=False, now=now)

        # From here control intent is durable. Simulate network timeout if requested.
        try:
            if fault == "timeout_before_accept":
                return self._mark_unknown(change_id, ErrorCode.TOOL_TIMEOUT.value, now, prewrite=True)
            outcome = self._execute_domain(
                action, change_id, change_payload_for_call, "X01", now,
            )
            if fault == "timeout_after_accept":
                return self._mark_unknown(change_id, ErrorCode.TOOL_TIMEOUT.value, now, prewrite=False)
            receipt = outcome["receipt"]
            return self._mark_success(change_id, receipt, now)
        except AppError as exc:
            if exc.code in TRANSIENT_CODES:
                return self._mark_unknown(change_id, exc.code.value, now, prewrite=False)
            self._mark_failed(change_id, exc.code.value, exc.message, now)
            raise
        except Exception as exc:  # ambiguous transport / unexpected: stay UNKNOWN
            try:
                return self._mark_unknown(
                    change_id, ErrorCode.TOOL_TIMEOUT.value, now, prewrite=False,
                )
            except Exception:
                raise AppError(ErrorCode.TOOL_TIMEOUT, str(exc)) from exc

    # ------------------------------------------------------------ receipt poll
    def poll_receipt(
        self,
        change_id: str,
        *,
        allow_resend: bool = False,
        actor_role: str = "X01",
        now: datetime | None = None,
        write_paused: bool | None = None,
    ) -> dict[str, Any]:
        """Query domain receipt; optional single same-key resend when NOT_FOUND."""
        now = default_now(now)
        conn = self._connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                change, gate, execution = self._read_execution(cur, change_id)
        finally:
            conn.close()
        if execution is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "execution not found")
        if execution["state"] == "SUCCEEDED":
            return self._outcome(execution, parse_json(execution["receipt_json"]), reused=True)
        if execution["state"] == "FAILED":
            return self._outcome(execution, None, reused=False)

        action = change["action"]
        receipt = self._query_domain_receipt(action, change_id)
        if receipt is not None:
            return self._mark_success(change_id, receipt, now, resolved_from_unknown=True)

        # NOT_FOUND in authoritative domain: stay UNKNOWN; optionally resend once.
        can_resend = (
            allow_resend
            and str(actor_role or "").upper() == "X01"
            and int(execution["resend_count"]) == 0
            and not self._paused(write_paused)
        )
        if allow_resend and str(actor_role or "").upper() != "X01":
            raise AppError(ErrorCode.ROLE_VIOLATION, "only executor X01 may resend")
        if can_resend:
            # Check approval/apply window is still valid before resending.
            cur_now = now
            conn = self._connect(autocommit=False)
            try:
                with conn.cursor() as cur:
                    expire_due_cur(cur, cur_now)
                    ch2, gate2, ex2 = self._read_execution(cur, change_id)
                    if ch2["status"] != "APPLYING" or ex2["state"] not in {"UNKNOWN", "EXECUTING"}:
                        conn.commit()
                        return self.poll_receipt(change_id, allow_resend=False, now=now)
                    cur.execute("SELECT * FROM runs WHERE run_id=%s", (ch2["run_id"],))
                    run = cur.fetchone()
                    if run is None or run["status"] != "IN_PROGRESS":
                        conn.commit()
                        return self._outcome(ex2, None, reused=False)
                    cur.execute(
                        "SELECT attempt_id, failure_count FROM attempts WHERE execution_id=%s "
                        "AND status IN ('STARTING','RUNNING') ORDER BY started_at DESC LIMIT 1",
                        (ex2["execution_id"],),
                    )
                    old_attempt = cur.fetchone()
                    if old_attempt is not None:
                        cur.execute(
                            "UPDATE attempts SET status='FAILED', error_code='TOOL_TIMEOUT', ended_at=%s "
                            "WHERE attempt_id=%s",
                            (cur_now, old_attempt["attempt_id"]),
                        )
                        retry_of = old_attempt["attempt_id"]
                        failure_count = int(old_attempt["failure_count"]) + 1
                    else:
                        retry_of = None
                        failure_count = 1
                    new_attempt = make_id("ATT-", change_id, "retry", time.time_ns())
                    cur.execute(
                        "INSERT INTO attempts (attempt_id, task_id, retry_of, failure_count, status, "
                        " execution_id, started_at) VALUES (%s,%s,%s,%s,'RUNNING',%s,%s)",
                        (new_attempt, ex2["task_id"], retry_of, failure_count, ex2["execution_id"], cur_now),
                    )
                    cur.execute(
                        "UPDATE executions SET resend_count=1, attempts=attempts+1, error_code=NULL, "
                        " last_checked_at=%s, updated_at=%s WHERE change_id=%s",
                        (cur_now, cur_now, change_id),
                    )
                    cur.execute(
                        "UPDATE tasks SET status='RUNNING', blocked_reason=NULL, current_attempt_id=%s, "
                        " updated_at=%s WHERE task_id=%s",
                        (new_attempt, cur_now, ex2["task_id"]),
                    )
                    emit_event(
                        cur, ch2["run_id"], ch2["session_id"], "execution.resend",
                        {"change_id": change_id, "attempt_id": new_attempt, "resend_count": 1},
                        cur_now,
                    )
                    audit_control(
                        cur, at=cur_now, actor="X01", actor_role="X01", action="execution.resend",
                        target=change_id, run_id=ch2["run_id"], change_id=change_id,
                        result="STARTED", detail={"attempt_id": new_attempt, "resend_count": 1},
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            try:
                effective = self._effective_payload(ch2, gate2)
                outcome = self._execute_domain(action, change_id, effective, "X01", cur_now)
                return self._mark_success(change_id, outcome["receipt"], cur_now)
            except AppError as exc:
                if exc.code in TRANSIENT_CODES:
                    return self._mark_unknown(change_id, exc.code.value, cur_now, prewrite=False)
                self._mark_failed(change_id, exc.code.value, exc.message, cur_now)
                raise
            except Exception:
                return self._mark_unknown(change_id, ErrorCode.TOOL_TIMEOUT.value, cur_now, prewrite=False)

        # Still not found: keep/record UNKNOWN + handoff ticket; never FAILED.
        ticket_no = self._ensure_handoff(
            change_id, reason="unknown_execution",
            summary=f"execution UNKNOWN for {change_id}; receipt NOT_FOUND, manual confirmation required",
            now=now,
        )
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE executions SET state='UNKNOWN', error_code=COALESCE(error_code,'TOOL_TIMEOUT'), "
                    " last_checked_at=%s, updated_at=%s WHERE change_id=%s AND state IN ('EXECUTING','UNKNOWN')",
                    (now, now, change_id),
                )
                cur.execute(
                    "SELECT e.*, t.task_id AS t_task_id FROM executions e "
                    "LEFT JOIN tasks t ON t.change_id=e.change_id WHERE e.change_id=%s",
                    (change_id,),
                )
                row = cur.fetchone()
                change2, _, _ = self._read_execution(cur, change_id)
                if row["state"] == "UNKNOWN" and change2["status"] == "APPLYING":
                    cur.execute(
                        "UPDATE tasks SET status='BLOCKED', blocked_reason='UNKNOWN_EXECUTION', updated_at=%s "
                        "WHERE change_id=%s AND status='RUNNING'",
                        (now, change_id),
                    )
            conn.commit()
            outcome = self._outcome(row, None, reused=False)
            outcome["handoff_ticket_no"] = ticket_no
            return outcome
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def resolve_unknown(
        self, change_id: str, *, allow_resend: bool = True, now: datetime | None = None,
        write_paused: bool | None = None,
    ) -> dict[str, Any]:
        return self.poll_receipt(
            change_id, allow_resend=allow_resend, actor_role="X01", now=now, write_paused=write_paused,
        )

    # ------------------------------------------------------------- read model
    def get_change_status(self, change_id: str) -> dict[str, Any]:
        conn = self._connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT c.*, g.gate_id, g.kind AS gate_kind, g.status AS gate_status, "
                    " g.decision_json, g.decided_by, g.decided_at, g.decided_via, "
                    " t.task_id, t.status AS task_status, t.blocked_reason, "
                    " e.execution_id, e.state AS execution_state, e.verify_state, e.error_code, "
                    " e.receipt_json, e.verify_json, e.attempts, e.resend_count "
                    "FROM changes c LEFT JOIN gates g ON g.change_id=c.change_id "
                    "LEFT JOIN tasks t ON t.change_id=c.change_id "
                    "LEFT JOIN executions e ON e.change_id=c.change_id WHERE c.change_id=%s",
                    (change_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
        receipt = parse_json(row["receipt_json"]) if row.get("receipt_json") else None
        verify = parse_json(row["verify_json"]) if row.get("verify_json") else None
        decision_json = parse_json(row.get("decision_json"))
        approved_sku_ids = None
        if isinstance(decision_json, dict) and isinstance(decision_json.get("approved_sku_ids"), list):
            approved_sku_ids = list(decision_json["approved_sku_ids"])
        presentation = summarize_action_payload(
            row["action"], parse_json(row.get("payload_json")), amount_cents=row.get("amount_cents"),
        )
        validity = derive_validity_fields(
            action=row["action"],
            change_status=row["status"],
            gate_status=row.get("gate_status"),
            expires_at=row.get("expires_at"),
            apply_expires_at=row.get("apply_expires_at"),
            demand_valid_until=row.get("demand_valid_until"),
            blocked_reason=row.get("blocked_reason"),
        )
        return {
            "change_id": row["change_id"],
            "session_id": row["session_id"],
            "run_id": row["run_id"],
            "user_id": row["user_id"],
            "action": row["action"],
            "domain": row["domain"],
            "write_actions": WRITE_ACTIONS[row["action"]],
            "status": row["status"],
            "risk_tier": row["risk_tier"],
            "amount_cents": row["amount_cents"],
            "payload_hash": row["payload_hash"],
            "snapshot_version": int(row["snapshot_version"]),
            "snapshot_hash": row["snapshot_hash"],
            "gate_id": row.get("gate_id"),
            "gate_kind": row.get("gate_kind"),
            "gate_status": row.get("gate_status"),
            "decision_json": decision_json,
            "approved_sku_ids": approved_sku_ids,
            "decided_by": row.get("decided_by"),
            "decided_at": row["decided_at"].isoformat() if row.get("decided_at") else None,
            "decided_via": row.get("decided_via"),
            "task_id": row.get("task_id"),
            "task_status": row.get("task_status"),
            "blocked_reason": row.get("blocked_reason"),
            "execution_id": row.get("execution_id"),
            "execution_state": row.get("execution_state"),
            "verify_state": row.get("verify_state"),
            "error_code": row.get("error_code"),
            "attempts": int(row["attempts"]) if row.get("attempts") is not None else 0,
            "resend_count": int(row["resend_count"]) if row.get("resend_count") is not None else 0,
            "receipt": receipt,
            "verify": verify,
            "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
            "apply_expires_at": row["apply_expires_at"].isoformat() if row["apply_expires_at"] else None,
            "supersedes_change_id": row.get("supersedes_change_id"),
            **validity,
            **presentation,
        }