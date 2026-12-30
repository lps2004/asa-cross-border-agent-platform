# -*- coding: utf-8 -*-
"""M18 transactional Outbox and signed webhook dispatcher.

Business transactions insert outbox rows in the same control-plane DB transaction
(gate.decided / execution.succeeded / execution.failed).  The dispatcher claims due
events with a lease, retries with exponential backoff, marks DEAD_LETTER after
max_attempts, and delivers an HMAC-SHA256 signed JSON envelope to a configured URL.
Delivery is at-least-once; receivers deduplicate by event_id.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request
import uuid
from datetime import timedelta
from typing import Any, Callable

from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, now_db

DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_LEASE_SECONDS = 60
DEFAULT_BACKOFF_BASE_S = 30
DEFAULT_SECRET = "asa-outbox-dev-secret"
SIGNATURE_HEADER = "X-ASA-Signature"


def outbox_secret(secret: str | None = None) -> str:
    if secret:
        return secret
    return (os.environ.get("ASA_OUTBOX_WEBHOOK_SECRET") or DEFAULT_SECRET).strip()


def outbox_webhook_url(url: str | None = None) -> str:
    if url is not None:
        return url
    return (os.environ.get("ASA_OUTBOX_WEBHOOK_URL") or "").strip()


def sign_body(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _intel_database_for(control_database: str | None) -> str:
    from scripts import _env

    _env.load_env()
    topo = _env.schema_topology()
    if control_database and (
        control_database == topo["control"]["test_name"] or control_database.endswith("_test")
    ):
        return topo["intel"]["test_name"]
    return topo["intel"]["name"]


def resolve_outbox_scope(control_database: str | None, user_id: str) -> tuple[str, str]:
    """Resolve a control-plane user to (tenant_id, first env_id) from asa_intel."""
    intel_db = _intel_database_for(control_database)
    conn = business_connect("intel", intel_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT u.tenant_id, e.env_id FROM users u "
                "JOIN environments e ON e.tenant_id=u.tenant_id "
                "WHERE u.user_id=%s ORDER BY e.env_id LIMIT 1",
                (user_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        return "TNT-UNKNOWN", "ENV-UNKNOWN"
    return str(row["tenant_id"]), str(row["env_id"])


def enqueue_event(
    cur, *, tenant_id: str, env_id: str, event_type: str, aggregate_type: str,
    aggregate_id: str, payload: dict[str, Any], now=None,
) -> str:
    """Insert an outbox row on the caller's existing control transaction cursor."""
    at = now or now_db()
    event_id = f"EVT-{uuid.uuid4().hex}"
    cur.execute(
        "INSERT INTO outbox_events (event_id, tenant_id, env_id, event_type, aggregate_type, "
        " aggregate_id, payload_json, status, attempts, next_attempt_at, created_at, updated_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,'PENDING',0,%s,%s,%s)",
        (
            event_id, tenant_id[:24], env_id[:24], event_type[:64], aggregate_type[:32],
            aggregate_id[:64], canonical_json(payload), at, at, at,
        ),
    )
    return event_id


def _post_webhook(url: str, body: bytes, headers: dict[str, str]) -> int:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - configured endpoint
            return int(response.status)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"webhook HTTP {exc.code}") from exc


class OutboxDispatcher:
    def __init__(
        self,
        control_database: str | None = None,
        *,
        webhook_url: str | None = None,
        secret: str | None = None,
        sender: Callable[[str, bytes, dict[str, str]], int] | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        backoff_base_s: int = DEFAULT_BACKOFF_BASE_S,
        now_fn: Callable[[], Any] | None = None,
    ) -> None:
        self.control_database = control_database
        self.webhook_url = outbox_webhook_url(webhook_url)
        self.secret = outbox_secret(secret)
        self.sender = sender
        self.max_attempts = max(1, int(max_attempts))
        self.lease_seconds = max(1, int(lease_seconds))
        self.backoff_base_s = max(0, int(backoff_base_s))
        self._now = now_fn or now_db

    def _conn(self, autocommit: bool = False):
        return business_connect(
            "control", self.control_database, autocommit=autocommit, dict_cursor=True,
        )

    def _claim(self, now, limit: int) -> list[dict[str, Any]]:
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT event_id FROM outbox_events "
                    "WHERE (status='PENDING' AND next_attempt_at<=%s) "
                    "   OR (status='PROCESSING' AND lease_until IS NOT NULL AND lease_until<=%s) "
                    "ORDER BY created_at, event_id LIMIT %s FOR UPDATE SKIP LOCKED",
                    (now, now, int(limit)),
                )
                ids = [row["event_id"] for row in cur.fetchall()]
                if not ids:
                    conn.commit()
                    return []
                placeholders = ",".join(["%s"] * len(ids))
                cur.execute(
                    f"UPDATE outbox_events SET status='PROCESSING', attempts=attempts+1, "
                    f" lease_until=%s, updated_at=%s WHERE event_id IN ({placeholders})",
                    (now + timedelta(seconds=self.lease_seconds), now, *ids),
                )
                cur.execute(
                    f"SELECT * FROM outbox_events WHERE event_id IN ({placeholders}) ORDER BY created_at, event_id",
                    tuple(ids),
                )
                rows = [dict(r) for r in cur.fetchall()]
            conn.commit()
            return rows
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _finish(self, event_id: str, *, sent: bool, error: str | None, now, attempts: int, next_at) -> None:
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                if sent:
                    cur.execute(
                        "UPDATE outbox_events SET status='SENT', sent_at=%s, last_error=NULL, "
                        " lease_until=NULL, updated_at=%s WHERE event_id=%s",
                        (now, now, event_id),
                    )
                elif attempts >= self.max_attempts:
                    cur.execute(
                        "UPDATE outbox_events SET status='DEAD_LETTER', last_error=%s, "
                        " lease_until=NULL, updated_at=%s WHERE event_id=%s",
                        ((error or "delivery failed")[:500], now, event_id),
                    )
                else:
                    cur.execute(
                        "UPDATE outbox_events SET status='PENDING', last_error=%s, "
                        " next_attempt_at=%s, lease_until=NULL, updated_at=%s WHERE event_id=%s",
                        ((error or "delivery failed")[:500], next_at, now, event_id),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _envelope(self, row: dict[str, Any]) -> bytes:
        payload = row.get("payload_json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {"raw": payload}
        created = row.get("created_at")
        occurred_at = created.isoformat() + "Z" if hasattr(created, "isoformat") else str(created)
        body = {
            "event_id": row["event_id"],
            "event_type": row["event_type"],
            "tenant_id": row["tenant_id"],
            "env_id": row["env_id"],
            "aggregate_type": row["aggregate_type"],
            "aggregate_id": row["aggregate_id"],
            "attempt": int(row.get("attempts") or 0),
            "occurred_at": occurred_at,
            "data": payload,
        }
        return json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")

    def dispatch_once(self, *, limit: int = 20, now=None) -> dict[str, Any]:
        at = now or self._now()
        if self.sender is None and not self.webhook_url:
            return {
                "configured": False, "claimed": 0, "sent": 0, "retried": 0, "dead_letter": 0, "errors": [],
            }
        rows = self._claim(at, limit)
        summary: dict[str, Any] = {
            "configured": True, "claimed": len(rows), "sent": 0, "retried": 0, "dead_letter": 0, "errors": [],
        }
        for row in rows:
            attempts = int(row.get("attempts") or 0)
            try:
                body = self._envelope(row)
                headers = {
                    "Content-Type": "application/json",
                    SIGNATURE_HEADER: sign_body(body, self.secret),
                    "X-ASA-Event-Id": str(row["event_id"]),
                    "X-ASA-Attempt": str(attempts),
                }
                status = (
                    self.sender(self.webhook_url, body, headers)
                    if self.sender is not None
                    else _post_webhook(self.webhook_url, body, headers)
                )
                if not (200 <= int(status) < 300):
                    raise RuntimeError(f"webhook returned HTTP {status}")
                self._finish(row["event_id"], sent=True, error=None, now=at, attempts=attempts, next_at=at)
                summary["sent"] += 1
            except Exception as exc:  # noqa: BLE001 - per-event failure isolation
                error = f"{type(exc).__name__}: {exc}"
                delay = min(3600, self.backoff_base_s * (2 ** max(0, attempts - 1)))
                next_at = at + timedelta(seconds=delay)
                self._finish(
                    row["event_id"], sent=False, error=error, now=at, attempts=attempts, next_at=next_at,
                )
                if attempts >= self.max_attempts:
                    summary["dead_letter"] += 1
                else:
                    summary["retried"] += 1
                summary["errors"].append({"event_id": row["event_id"], "attempt": attempts, "error": error[:200]})
        return summary


def outbox_stats(control_database: str | None = None) -> dict[str, int]:
    conn = business_connect("control", control_database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*) AS n FROM outbox_events GROUP BY status")
            rows = cur.fetchall()
    finally:
        conn.close()
    stats = {"PENDING": 0, "PROCESSING": 0, "SENT": 0, "DEAD_LETTER": 0}
    for row in rows:
        stats[str(row["status"])] = int(row["n"])
    return stats


__all__ = [
    "DEFAULT_SECRET", "OutboxDispatcher", "SIGNATURE_HEADER", "enqueue_event", "outbox_secret",
    "outbox_stats", "outbox_webhook_url", "resolve_outbox_scope", "sign_body",
]
