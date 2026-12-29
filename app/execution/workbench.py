# -*- coding: utf-8 -*-
"""M4 workbench read model: sessions / trajectory / approvals / receipts / verify / reconcile.

This is the backend foundation for the future web workbench (M7).  It exposes a
single `snapshot()` read model plus focused list methods, all backed by the
append-only control ledger and the execution/reconcile services.
"""
from __future__ import annotations

from typing import Any

from app.decisions.gate_ledger import parse_json
from app.execution.presentation import action_label, summarize_action_payload, write_action_labels
from app.execution.service import ExecutionService, WRITE_ACTIONS
from app.infrastructure.db import business_connect
from app.infrastructure.util import now_db


class WorkbenchService:
    def __init__(
        self,
        control_database: str | None = None,
        *,
        execution: ExecutionService | None = None,
    ) -> None:
        self.control_database = control_database
        self.execution = execution or ExecutionService(control_database=control_database)

    def _connect(self):
        return business_connect("control", self.control_database, autocommit=True, dict_cursor=True)

    @staticmethod
    def _iso(value: Any) -> str | None:
        return value.isoformat() if value is not None and hasattr(value, "isoformat") else value

    def sessions(self, limit: int = 50, user_id: str | None = None) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                sql = (
                    "SELECT s.session_id, s.user_id, s.created_at, s.last_active_at, "
                    " (SELECT COUNT(*) FROM runs r WHERE r.session_id=s.session_id) AS run_count, "
                    " (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.session_id) AS message_count, "
                    " (SELECT COUNT(*) FROM changes c WHERE c.session_id=s.session_id) AS change_count "
                    "FROM sessions s "
                )
                params: list[Any] = []
                if user_id is not None:
                    sql += "WHERE s.user_id=%s "
                    params.append(user_id)
                sql += "ORDER BY s.last_active_at DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
        finally:
            conn.close()
        return [
            {
                "session_id": r["session_id"], "user_id": r["user_id"],
                "created_at": self._iso(r["created_at"]), "last_active_at": self._iso(r["last_active_at"]),
                "run_count": int(r["run_count"]), "message_count": int(r["message_count"]),
                "change_count": int(r["change_count"]),
            }
            for r in rows
        ]

    def trajectory(self, limit: int = 100, user_id: str | None = None) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                sql = (
                    "SELECT e.id, e.run_id, e.session_id, e.seq, e.at, e.kind, e.payload_json "
                    "FROM events e JOIN sessions s ON s.session_id=e.session_id "
                )
                params: list[Any] = []
                if user_id is not None:
                    sql += "WHERE s.user_id=%s "
                    params.append(user_id)
                sql += "ORDER BY e.id DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
        finally:
            conn.close()
        rows.reverse()
        return [
            {
                "id": int(r["id"]), "run_id": r["run_id"], "session_id": r["session_id"],
                "seq": int(r["seq"]), "at": self._iso(r["at"]), "kind": r["kind"],
                "payload": parse_json(r["payload_json"]) or {},
            }
            for r in rows
        ]

    def approvals(self, limit: int = 100, user_id: str | None = None,
                  user_ids: list[str] | None = None, *, executable_only: bool = False,
                  now: Any = None) -> list[dict[str, Any]]:
        if user_ids is not None and len(user_ids) == 0:
            return []
        where: list[str] = []
        params: list[Any] = []
        if user_ids is not None:
            placeholders = ",".join(["%s"] * len(user_ids))
            where.append(f"c.user_id IN ({placeholders})")
            params.extend(user_ids)
        elif user_id is not None:
            where.append("c.user_id=%s")
            params.append(user_id)
        if executable_only:
            current = now or now_db()
            where.extend([
                "g.status=%s", "c.status=%s",
                "(g.expires_at IS NULL OR g.expires_at > %s)",
                "(c.apply_expires_at IS NULL OR c.apply_expires_at > %s)",
            ])
            params.extend(["APPROVED", "APPROVED", current, current])
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                sql = (
                    "SELECT g.gate_id, g.change_id, g.kind, g.status, g.consumer_generation, "
                    " g.payload_hash, g.expires_at, g.decided_by, g.decided_at, g.decided_via, "
                    " g.decision_json, c.session_id, c.run_id, c.user_id, c.action, c.risk_tier, "
                    " c.amount_cents, c.status AS change_status, c.apply_expires_at, c.payload_json, "
                    " t.status AS task_status "
                    "FROM gates g JOIN changes c ON c.change_id=g.change_id "
                    "LEFT JOIN tasks t ON t.change_id=c.change_id "
                )
                if where:
                    sql += "WHERE " + " AND ".join(where) + " "
                sql += "ORDER BY g.created_at DESC, g.gate_id DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
        finally:
            conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            decision_json = parse_json(r["decision_json"])
            approved_sku_ids = None
            if isinstance(decision_json, dict) and isinstance(decision_json.get("approved_sku_ids"), list):
                approved_sku_ids = list(decision_json["approved_sku_ids"])
            presentation = summarize_action_payload(
                r["action"], parse_json(r.get("payload_json")),
                amount_cents=r.get("amount_cents"),
            )
            out.append({
                "gate_id": r["gate_id"], "change_id": r["change_id"], "kind": r["kind"],
                "status": r["status"], "consumer_generation": int(r["consumer_generation"]),
                "payload_hash": r["payload_hash"], "expires_at": self._iso(r["expires_at"]),
                "apply_expires_at": self._iso(r["apply_expires_at"]),
                "decided_by": r["decided_by"], "decided_at": self._iso(r["decided_at"]),
                "decided_via": r["decided_via"], "decision_json": decision_json,
                "approved_sku_ids": approved_sku_ids,
                "session_id": r["session_id"], "run_id": r["run_id"], "user_id": r["user_id"],
                "action": r["action"], "write_actions": WRITE_ACTIONS.get(r["action"], []),
                "risk_tier": r["risk_tier"], "amount_cents": r["amount_cents"],
                "change_status": r["change_status"], "task_status": r["task_status"],
                **presentation,
            })
        return out

    def receipts(self, limit: int = 100, user_id: str | None = None,
                 user_ids: list[str] | None = None) -> list[dict[str, Any]]:
        if user_ids is not None and len(user_ids) == 0:
            return []
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                sql = (
                    "SELECT e.change_id, e.execution_id, e.idempotency_key, e.state, e.verify_state, "
                    " e.attempts, e.resend_count, e.error_code, e.receipt_json, e.created_at, e.updated_at, "
                    " c.action, c.session_id, c.run_id, c.status AS change_status "
                    "FROM executions e JOIN changes c ON c.change_id=e.change_id "
                )
                params: list[Any] = []
                if user_ids is not None:
                    placeholders = ",".join(["%s"] * len(user_ids))
                    sql += f"WHERE c.user_id IN ({placeholders}) "
                    params.extend(user_ids)
                elif user_id is not None:
                    sql += "WHERE c.user_id=%s "
                    params.append(user_id)
                sql += "ORDER BY e.created_at DESC, e.change_id DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
        finally:
            conn.close()
        out = []
        for r in rows:
            receipt = parse_json(r["receipt_json"]) if r.get("receipt_json") else None
            identifiers: dict[str, Any] = {}
            if receipt:
                for key in ("purchase_orders", "shipping_orders"):
                    if key in receipt:
                        identifiers[key] = [
                            x.get("po_no") or x.get("shipping_no") for x in receipt[key]
                        ]
                for key in ("refund_no", "change_no", "ticket_no"):
                    if receipt.get(key):
                        identifiers[key] = receipt[key]
            actions = (receipt or {}).get("write_actions", WRITE_ACTIONS.get(r["action"], []))
            out.append({
                "change_id": r["change_id"], "execution_id": r["execution_id"],
                "idempotency_key": r["idempotency_key"], "action": r["action"],
                "action_label": action_label(r["action"]),
                "state": r["state"], "verify_state": r["verify_state"],
                "change_status": r["change_status"], "session_id": r["session_id"],
                "run_id": r["run_id"], "attempts": int(r["attempts"]),
                "resend_count": int(r["resend_count"]), "error_code": r["error_code"],
                "created_at": self._iso(r["created_at"]), "updated_at": self._iso(r["updated_at"]),
                "identifiers": identifiers,
                "amount_cents": (receipt or {}).get("amount_cents") or (receipt or {}).get("total_amount_cents"),
                "write_actions": actions,
                "write_action_labels": write_action_labels(r["action"], actions),
            })
        return out

    def verifications(self, limit: int = 100, user_id: str | None = None,
                      user_ids: list[str] | None = None) -> list[dict[str, Any]]:
        if user_ids is not None and len(user_ids) == 0:
            return []
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                sql = (
                    "SELECT e.change_id, c.action, e.verify_state, e.verify_json, e.verified_at, "
                    " e.updated_at FROM executions e JOIN changes c ON c.change_id=e.change_id "
                )
                params: list[Any] = []
                if user_ids is not None:
                    placeholders = ",".join(["%s"] * len(user_ids))
                    sql += f"WHERE c.user_id IN ({placeholders}) "
                    params.extend(user_ids)
                elif user_id is not None:
                    sql += "WHERE c.user_id=%s "
                    params.append(user_id)
                sql += "ORDER BY e.updated_at DESC, e.change_id DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
        finally:
            conn.close()
        return [
            {
                "change_id": r["change_id"], "action": r["action"],
                "action_label": action_label(r["action"]),
                "verify_state": r["verify_state"], "verified_at": self._iso(r["verified_at"]),
                "verify": parse_json(r["verify_json"]) if r.get("verify_json") else None,
            }
            for r in rows
        ]

    def reconcile(self, now=None) -> dict[str, Any]:
        return self.execution.reconcile(now=now)

    def snapshot(self, *, limit: int = 50, include_reconcile: bool = True,
                 user_id: str | None = None) -> dict[str, Any]:
        data = {
            "generated_at": now_db().strftime("%Y-%m-%dT%H:%M:%S"),
            "sessions": self.sessions(limit=limit, user_id=user_id),
            "trajectory": self.trajectory(limit=limit * 2, user_id=user_id),
            "approvals": self.approvals(limit=limit, user_id=user_id),
            "receipts": self.receipts(limit=limit, user_id=user_id),
            "verifications": self.verifications(limit=limit, user_id=user_id),
        }
        if include_reconcile:
            data["reconcile"] = self.reconcile()
        return data