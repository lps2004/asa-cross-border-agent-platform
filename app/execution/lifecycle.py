# -*- coding: utf-8 -*-
"""Post-execution lifecycle mixin: verify, review, startup recovery and reconcile.

Kept in a separate module so ExecutionService stays focused on apply/receipt
state transitions. Methods operate on the ExecutionService host object.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.decisions.gate_ledger import audit_control, default_now, emit_event, parse_json
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, make_id


class ExecutionLifecycleMixin:
    # ----------------------------------------------------------------- verify
    def verify_change(
        self, change_id: str, *, now: datetime | None = None, actor_role: str | None = None,
    ) -> dict[str, Any]:
        now = default_now(now)
        conn = self._connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                change, gate, execution = self._read_execution(cur, change_id)
        finally:
            conn.close()
        if execution is None or execution["state"] != "SUCCEEDED":
            raise AppError(ErrorCode.VERIFY_NOT_READY, "execution has not succeeded")
        action = change["action"]
        payload = parse_json(change["payload_json"]) or {}
        if action == "replenishment":
            result = self.supply.verify_replenishment(change_id)
        elif action in {"refund", "address_change"}:
            result = self.trade.verify_trade_change(change_id, action, payload)
        elif action == "internal_ticket":
            result = self.crm.verify_ticket(change_id, payload)
        else:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported action: {action}")
        verify_state = result["verify_state"]
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE executions SET verify_state=%s, verify_json=%s, verified_at=%s, updated_at=%s "
                    "WHERE change_id=%s",
                    (verify_state, canonical_json(result), now, now, change_id),
                )
                emit_event(
                    cur, change["run_id"], change["session_id"], "verify.completed",
                    {
                        "change_id": change_id, "verify_state": verify_state,
                        "mismatches": result.get("mismatches", []),
                    },
                    now,
                )
                audit_control(
                    cur, at=now, actor=(actor_role or "A08"), actor_role=actor_role,
                    action="execution.verify", target=change_id, run_id=change["run_id"],
                    change_id=change_id, result=verify_state,
                    error_code=(ErrorCode.VERIFY_MISMATCH.value if verify_state != "OK" else None),
                    detail={"mismatches": result.get("mismatches", [])},
                )
                if verify_state != "OK":
                    ticket_no = make_id("HT-", change_id, "verify_mismatch")
                    cur.execute("SELECT ticket_no FROM handoff_tickets WHERE ticket_no=%s", (ticket_no,))
                    if cur.fetchone() is None:
                        cur.execute(
                            "INSERT INTO handoff_tickets (ticket_no, session_id, run_id, user_id, reason, "
                            " summary, change_id, status, created_at) VALUES (%s,%s,%s,%s,'verify_mismatch',%s,%s,'OPEN',%s)",
                            (
                                ticket_no, change["session_id"], change["run_id"], change["user_id"],
                                f"verify mismatch for {change_id}: {','.join(result.get('mismatches', []))}"[:500],
                                change_id, now,
                            ),
                        )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"change_id": change_id, **result}

    def review_execution(
        self, change_id: str, *, reviewer_role: str = "A08", now: datetime | None = None,
    ) -> dict[str, Any]:
        if str(reviewer_role or "").upper() != "A08":
            raise AppError(ErrorCode.ROLE_VIOLATION, "only reviewer A08 may review execution")
        now = default_now(now)
        conn = self._connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                change, gate, execution = self._read_execution(cur, change_id)
                cur.execute("SELECT payload_hash FROM changes WHERE change_id=%s", (change_id,))
                payload_hash = cur.fetchone()["payload_hash"]
                cur.execute("SELECT receipt_json FROM executions WHERE change_id=%s", (change_id,))
                receipt = parse_json(cur.fetchone()["receipt_json"]) if execution else None
        finally:
            conn.close()
        if execution is None or execution["state"] != "SUCCEEDED":
            raise AppError(ErrorCode.VERIFY_NOT_READY, "execution has not succeeded")
        if execution["verify_state"] == "PENDING":
            raise AppError(ErrorCode.VERIFY_NOT_READY, "verify must run before review")
        checks = [
            {"code": "R-01", "name": "execution SUCCEEDED with receipt", "ok": receipt is not None},
            {"code": "R-02", "name": "verify_state is OK", "ok": execution["verify_state"] == "OK"},
            {"code": "R-03", "name": "change status APPLIED", "ok": change["status"] == "APPLIED"},
            {"code": "R-04", "name": "receipt bound to change id",
             "ok": bool(receipt and receipt.get("change_id") == change_id)},
            {"code": "R-05", "name": "payload hash present", "ok": bool(payload_hash)},
        ]
        verdict = "PASS" if all(c["ok"] for c in checks) else "REVISE"
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                emit_event(
                    cur, change["run_id"], change["session_id"], "review_result",
                    {"change_id": change_id, "reviewer_role": "A08", "verdict": verdict,
                     "checks": checks},
                    now,
                )
                audit_control(
                    cur, at=now, actor="A08", actor_role="A08", action="execution.review",
                    target=change_id, run_id=change["run_id"], change_id=change_id,
                    result=verdict, detail={"checks": checks},
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"change_id": change_id, "reviewer_role": "A08", "verdict": verdict, "checks": checks}

    # -------------------------------------------------------------- recovery
    def recover_on_startup(self, now: datetime | None = None) -> dict[str, Any]:
        now = default_now(now)
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE agent_runs SET status='TIMEOUT', error_code='PROCESS_RESTART', ended_at=%s "
                    "WHERE status='RUNNING'",
                    (now,),
                )
                agent_runs = cur.rowcount
                cur.execute(
                    "UPDATE delegations SET status='FAILED', error_code='PROCESS_RESTART', "
                    "accepted_at=COALESCE(accepted_at, %s), ended_at=%s "
                    "WHERE status IN ('PENDING','ACCEPTED')",
                    (now, now),
                )
                delegations = cur.rowcount
                cur.execute(
                    "UPDATE attempts SET status='FAILED', error_code='PROCESS_RESTART', ended_at=%s "
                    "WHERE status IN ('STARTING','RUNNING')",
                    (now,),
                )
                attempts = cur.rowcount
                cur.execute(
                    "UPDATE tasks SET status='BLOCKED', blocked_reason='PROCESS_RESTART', updated_at=%s "
                    "WHERE status='RUNNING'",
                    (now,),
                )
                cur.execute("SELECT change_id FROM executions WHERE state IN ('EXECUTING','UNKNOWN')")
                pending = [r["change_id"] for r in cur.fetchall()]
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        resolved: list[str] = []
        unknown: list[str] = []
        for change_id in pending:
            outcome = self.poll_receipt(change_id, allow_resend=False, now=now)
            if outcome["state"] == "SUCCEEDED":
                resolved.append(change_id)
            else:
                unknown.append(change_id)
        return {
            "checked_at": now.isoformat(),
            "agent_runs_timed_out": int(agent_runs),
            "delegations_failed": int(delegations),
            "attempts_failed": int(attempts),
            "executions_checked": len(pending),
            "resolved": resolved,
            "unknown": unknown,
            "resent": 0,
        }

    # -------------------------------------------------------------- reconcile
    def reconcile(self, *, now: datetime | None = None) -> dict[str, Any]:
        now = default_now(now)
        conn = self._connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT e.change_id, e.idempotency_key, e.state, e.receipt_json, e.error_code, "
                    " c.action, c.status AS change_status FROM executions e "
                    " JOIN changes c ON c.change_id=e.change_id ORDER BY e.created_at, e.change_id"
                )
                control_rows = list(cur.fetchall())
        finally:
            conn.close()

        supply_receipts = {r["change_id"]: r["receipt"] for r in self.supply.list_replenishment_receipts()}
        trade_rows = self.trade.list_trade_receipts()
        trade_receipts = {r["idempotency_key"]: r["receipt"] for r in trade_rows}
        crm_rows = self.crm.list_receipts()
        crm_receipts = {r["idempotency_key"]: r["receipt"] for r in crm_rows}

        duplicates = 0
        for keys in ([r["change_id"] for r in self.supply.list_replenishment_receipts()],
                     [r["idempotency_key"] for r in trade_rows],
                     [r["idempotency_key"] for r in crm_rows]):
            duplicates += len(keys) - len(set(keys))

        amount_mismatches = 0
        orphans = 0
        unknown: list[str] = []
        mismatches: list[dict[str, Any]] = []
        matched_keys: set[str] = set()
        for row in control_rows:
            cid = row["change_id"]
            action = row["action"]
            state = row["state"]
            if state == "SUCCEEDED":
                control_receipt = parse_json(row["receipt_json"]) or {}
                if action == "replenishment":
                    domain = supply_receipts.get(cid)
                elif action in {"refund", "address_change"}:
                    domain = trade_receipts.get(cid)
                elif action == "internal_ticket":
                    domain = crm_receipts.get(cid)
                else:
                    domain = None
                if domain is None:
                    orphans += 1
                    mismatches.append({"type": "orphan_control", "change_id": cid})
                    continue
                matched_keys.add(cid)
                if canonical_json(control_receipt) != canonical_json(domain):
                    amount_a = control_receipt.get("amount_cents", control_receipt.get("total_amount_cents"))
                    amount_b = domain.get("amount_cents", domain.get("total_amount_cents"))
                    amount_mismatches += 1
                    mismatches.append({
                        "type": "receipt_mismatch", "change_id": cid,
                        "control": amount_a, "domain": amount_b,
                    })
            elif state in {"EXECUTING", "UNKNOWN"}:
                unknown.append(cid)
            elif state == "FAILED":
                domain = None
                if action == "replenishment":
                    domain = supply_receipts.get(cid)
                elif action in {"refund", "address_change"}:
                    domain = trade_receipts.get(cid)
                elif action == "internal_ticket":
                    domain = crm_receipts.get(cid)
                if domain is not None:
                    orphans += 1
                    mismatches.append({"type": "orphan_failed_write", "change_id": cid})

        for cid in supply_receipts:
            if cid not in matched_keys and cid not in {r["change_id"] for r in control_rows}:
                orphans += 1
                mismatches.append({"type": "orphan_supply", "change_id": cid})
        control_ids = {r["change_id"] for r in control_rows}
        for cid in trade_receipts:
            if cid not in control_ids:
                orphans += 1
                mismatches.append({"type": "orphan_trade", "change_id": cid})
        for cid in crm_receipts:
            if cid not in control_ids:
                orphans += 1
                mismatches.append({"type": "orphan_crm", "change_id": cid})

        report = {
            "checked_at": now.isoformat(),
            "control_executions": len(control_rows),
            "domain_receipts": len(supply_receipts) + len(trade_receipts) + len(crm_receipts),
            "duplicates": duplicates,
            "amount_mismatches": amount_mismatches,
            "orphans": orphans,
            "unknown": unknown,
            "ok": duplicates == 0 and amount_mismatches == 0 and orphans == 0,
            "mismatches": mismatches,
        }
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                audit_control(
                    cur, at=now, actor="reconcile_job", actor_role=None, action="reconcile.run",
                    target="reconcile", run_id=None, change_id=None,
                    result="OK" if report["ok"] else "MISMATCH",
                    detail={k: report[k] for k in ("control_executions", "domain_receipts",
                                                    "duplicates", "amount_mismatches", "orphans", "unknown")},
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return report