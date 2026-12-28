# -*- coding: utf-8 -*-
"""M4 CRM sandbox: append-only internal tickets + idempotent receipt store.

This is the local stand-in for the CRM sandbox (:8050).  It intentionally has
no email / SMS / platform-message channel: only `internal_only=1` tickets are
accepted and receipts record `customer_notified=False`, `notifications_sent=[]`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, now_db, sha256_hex

ROOT = Path(__file__).resolve().parents[2]
_LOCK = threading.Lock()


def _default_store_path() -> Path:
    env = os.environ.get("ASA_CRM_STORE_PATH")
    if env:
        return Path(env)
    return ROOT / "data" / "crm_sandbox.sqlite3"


def _parse(value: str | None) -> Any:
    if value is None:
        return None
    return json.loads(value)


class CrmTicketService:
    def __init__(self, store_path: str | Path | None = None) -> None:
        self.store_path = Path(store_path) if store_path else _default_store_path()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.store_path), timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with _LOCK:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS sequences (
                        name TEXT PRIMARY KEY,
                        seq_value INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS tickets (
                        ticket_no TEXT PRIMARY KEY,
                        idempotency_key TEXT NOT NULL UNIQUE,
                        change_id TEXT NOT NULL UNIQUE,
                        order_no TEXT NOT NULL,
                        subject TEXT NOT NULL,
                        detail TEXT NOT NULL,
                        internal_only INTEGER NOT NULL CHECK (internal_only = 1),
                        status TEXT NOT NULL CHECK (status = 'OPEN'),
                        operator TEXT NOT NULL,
                        via TEXT NOT NULL DEFAULT 'after_sales_agent',
                        request_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS executions (
                        idempotency_key TEXT PRIMARY KEY,
                        change_id TEXT NOT NULL UNIQUE,
                        request_hash TEXT NOT NULL,
                        receipt_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        at TEXT NOT NULL,
                        actor TEXT NOT NULL,
                        action TEXT NOT NULL,
                        target TEXT NOT NULL,
                        result TEXT NOT NULL,
                        error_code TEXT,
                        detail_json TEXT
                    );
                    """
                )
            finally:
                conn.close()

    @staticmethod
    def _tx_now(now: datetime | None) -> datetime:
        if now is None:
            return now_db()
        return now.replace(tzinfo=None) if now.tzinfo is not None else now

    @staticmethod
    def _iso(now: datetime) -> str:
        return now.strftime("%Y-%m-%dT%H:%M:%S")

    @staticmethod
    def _next_seq(conn: sqlite3.Connection, name: str) -> int:
        row = conn.execute("SELECT seq_value FROM sequences WHERE name=?", (name,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO sequences (name, seq_value) VALUES (?, 1)", (name,))
            return 1
        seq = int(row["seq_value"]) + 1
        conn.execute("UPDATE sequences SET seq_value=? WHERE name=?", (seq, name))
        return seq

    @staticmethod
    def _audit(
        conn: sqlite3.Connection, *, at: str, actor: str, action: str, target: str,
        result: str, error_code: str | None = None, detail: dict[str, Any] | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO audit_log (at, actor, action, target, result, error_code, detail_json) "
            "VALUES (?,?,?,?,?,?,?)",
            (at, actor, action, target, result, error_code, canonical_json(detail) if detail is not None else None),
        )

    def _existing(self, conn: sqlite3.Connection, change_id: str):
        return conn.execute("SELECT * FROM executions WHERE idempotency_key=?", (change_id,)).fetchone()

    def _reject_audit(
        self, *, at: str, change_id: str, result: str, error_code: str, detail: dict[str, Any],
    ) -> None:
        conn = self._connect()
        try:
            self._audit(
                conn, at=at, actor="crm_service", action="internal_ticket.create",
                target=change_id, result=result, error_code=error_code, detail=detail,
            )
        finally:
            conn.close()

    def execute_ticket(
        self, change_id: str, payload: dict[str, Any], *, operator: str, now: datetime | None = None,
    ) -> dict[str, Any]:
        now = self._tx_now(now)
        at = self._iso(now)
        payload = dict(payload)
        request_hash = sha256_hex(canonical_json(payload))
        order_no = str(payload.get("order_no") or "")
        subject = str(payload.get("subject") or "").strip()
        detail = str(payload.get("detail") or "").strip()
        with _LOCK:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = self._existing(conn, change_id)
                if existing is not None:
                    if existing["request_hash"] == request_hash:
                        receipt = _parse(existing["receipt_json"])
                        conn.execute("COMMIT")
                        return {"state": "SUCCEEDED", "reused": True, "receipt": receipt, "request_hash": request_hash}
                    self._audit(
                        conn, at=at, actor="crm_service", action="internal_ticket.create",
                        target=change_id, result="CONFLICT",
                        error_code=ErrorCode.IDEMPOTENCY_CONFLICT.value,
                        detail={"request_hash": request_hash},
                    )
                    conn.execute("COMMIT")
                    raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "same idempotency key with different payload")
                if payload.get("internal_only") is not True:
                    raise AppError(ErrorCode.INTERNAL_TICKET_ONLY, "only internalOnly=true tickets are allowed")
                if not order_no or not subject or not detail:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "order_no, subject and detail are required")
                if len(subject) > 120 or len(detail) > 1000:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "subject/detail exceeds length limit")
                seq = self._next_seq(conn, f"ticket:{now.strftime('%Y%m%d')}")
                ticket_no = f"CT-{now.strftime('%Y%m%d')}-{seq:04d}"
                conn.execute(
                    "INSERT INTO tickets (ticket_no, idempotency_key, change_id, order_no, subject, detail, "
                    " internal_only, status, operator, via, request_hash, created_at) "
                    "VALUES (?,?,?,?,?,?,1,'OPEN',?,'after_sales_agent',?,?)",
                    (ticket_no, change_id, change_id, order_no, subject, detail, operator, request_hash, at),
                )
                receipt = {
                    "change_id": change_id,
                    "idempotency_key": change_id,
                    "action": "internal_ticket",
                    "write_actions": ["create_internal_ticket"],
                    "ticket_no": ticket_no,
                    "order_no": order_no,
                    "subject": subject,
                    "detail": detail,
                    "internal_only": True,
                    "status": "OPEN",
                    "customer_notified": False,
                    "notifications_sent": [],
                    "request_hash": request_hash,
                }
                conn.execute(
                    "INSERT INTO executions (idempotency_key, change_id, request_hash, receipt_json, created_at) "
                    "VALUES (?,?,?,?,?)",
                    (change_id, change_id, request_hash, canonical_json(receipt), at),
                )
                self._audit(
                    conn, at=at, actor="crm_service", action="internal_ticket.create",
                    target=change_id, result="SUCCEEDED",
                    detail={"ticket_no": ticket_no, "order_no": order_no, "internal_only": True},
                )
                conn.execute("COMMIT")
                return {"state": "SUCCEEDED", "reused": False, "receipt": receipt, "request_hash": request_hash}
            except AppError as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                if exc.code not in {ErrorCode.IDEMPOTENCY_CONFLICT, ErrorCode.INTERNAL_TICKET_ONLY}:
                    self._reject_audit(
                        at=at, change_id=change_id, result="REJECTED",
                        error_code=exc.code.value, detail={"message": exc.message[:200]},
                    )
                raise
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                from sqlite3 import IntegrityError

                if isinstance(exc, IntegrityError):
                    row = self._existing(conn, change_id)
                    if row is not None and row["request_hash"] == request_hash:
                        return {
                            "state": "SUCCEEDED", "reused": True,
                            "receipt": _parse(row["receipt_json"]), "request_hash": request_hash,
                        }
                    raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "idempotency key conflict") from exc
                raise
            finally:
                conn.close()

    def get_receipt(self, change_id: str) -> dict[str, Any] | None:
        with _LOCK:
            conn = self._connect()
            try:
                row = self._existing(conn, change_id)
            finally:
                conn.close()
        if row is None:
            return None
        receipt = _parse(row["receipt_json"])
        receipt["_request_hash"] = row["request_hash"]
        return receipt

    def has_receipt(self, change_id: str) -> bool:
        return self.get_receipt(change_id) is not None

    def verify_ticket(
        self, change_id: str, payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(code: str, name: str, ok: bool, detail: Any = None) -> None:
            checks.append({"code": code, "name": name, "ok": bool(ok), "detail": detail})

        payload = payload or {}
        with _LOCK:
            conn = self._connect()
            try:
                ex = self._existing(conn, change_id)
                rows = conn.execute(
                    "SELECT * FROM tickets WHERE idempotency_key=?", (change_id,)
                ).fetchall()
                audit_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM audit_log WHERE target=? AND action='internal_ticket.create' "
                    "AND result='SUCCEEDED'",
                    (change_id,),
                ).fetchone()["c"]
            finally:
                conn.close()
        add("V-C01", "CRM receipt and single ticket exist", ex is not None and len(rows) == 1,
            {"tickets": len(rows)})
        if ex is None or len(rows) != 1:
            mismatches = [c["code"] for c in checks if not c["ok"]]
            return {"verify_state": "MISMATCH", "checks": checks, "mismatches": mismatches}
        receipt = _parse(ex["receipt_json"])
        ticket = rows[0]
        add("V-C02", "ticket is internalOnly and OPEN",
            int(ticket["internal_only"]) == 1 and ticket["status"] == "OPEN"
            and receipt.get("internal_only") is True,
            None)
        add("V-C03", "ticket fields match frozen payload",
            ticket["order_no"] == payload.get("order_no") == receipt.get("order_no")
            and ticket["subject"] == payload.get("subject") == receipt.get("subject")
            and ticket["detail"] == payload.get("detail") == receipt.get("detail"),
            None)
        add("V-C04", "no external notification channel used",
            receipt.get("customer_notified") is False and receipt.get("notifications_sent") == [],
            None)
        add("V-C05", "CRM sandbox audit has succeeded entry", int(audit_count) >= 1, None)
        mismatches = [c["code"] for c in checks if not c["ok"]]
        return {
            "verify_state": "OK" if not mismatches else "MISMATCH",
            "checks": checks,
            "mismatches": mismatches,
        }

    def list_receipts(self) -> list[dict[str, Any]]:
        with _LOCK:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT idempotency_key, change_id, request_hash, receipt_json, created_at "
                    "FROM executions ORDER BY created_at, idempotency_key"
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "idempotency_key": r["idempotency_key"],
                "change_id": r["change_id"],
                "request_hash": r["request_hash"],
                "receipt": _parse(r["receipt_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def list_tickets(self) -> list[dict[str, Any]]:
        with _LOCK:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM tickets ORDER BY created_at, ticket_no").fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]