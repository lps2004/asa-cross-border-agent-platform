# -*- coding: utf-8 -*-
"""M6 alert lifecycle: deterministic dedup, claim and close (never mutates source records)."""
from __future__ import annotations

from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.db import business_connect
from app.infrastructure.util import now_db, sha256_hex


def alert_dedup_key(
    tenant_id: str, env_id: str, scene: str, object_type: str, object_id: str,
    window_key: str, rule_version: str,
) -> str:
    raw = "|".join([tenant_id, env_id, scene, object_type, object_id, window_key, rule_version])
    return sha256_hex(raw)


class AlertService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _conn(self, *, autocommit: bool = True):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    @staticmethod
    def _row(cur, alert_id: str) -> dict[str, Any] | None:
        cur.execute("SELECT * FROM alerts WHERE alert_id=%s", (alert_id,))
        row = cur.fetchone()
        return dict(row) if row else None

    def raise_alert(
        self, *, tenant_id: str, env_id: str, scene: str, object_type: str, object_id: str,
        window_key: str, rule_version: str, actor: str = "system", trace_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotently create or return the single alert row for (object, window, rule)."""
        dedup = alert_dedup_key(tenant_id, env_id, scene, object_type, object_id, window_key, rule_version)
        alert_id = "ALT-" + dedup[:16]
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                existing = self._row(cur, alert_id)
                if existing:
                    return existing, False
                now = now_db()
                cur.execute(
                    "INSERT INTO alerts (alert_id, tenant_id, env_id, scene, object_type, object_id, "
                    "window_key, rule_version, dedup_key, status, claimed_by, claimed_at, closed_at, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'OPEN',NULL,NULL,NULL,%s)",
                    (alert_id, tenant_id, env_id, scene, object_type, object_id, window_key,
                     rule_version, dedup, now),
                )
                append_intel_audit(
                    conn, actor=actor, action="alert_raise", target=alert_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "scene": scene,
                            "object_type": object_type, "object_id": object_id,
                            "window_key": window_key, "rule_version": rule_version,
                            "dedup_key": dedup, "trace_id": trace_id},
                    role_code="system", trace_id=trace_id,
                )
                row = self._row(cur, alert_id)
                return row or {}, True
        finally:
            conn.close()

    def get_alert(self, alert_id: str, *, tenant_id: str, env_id: str) -> dict[str, Any]:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                row = self._row(cur, alert_id)
                if not row or row["tenant_id"] != tenant_id or row["env_id"] != env_id:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "alert not found in scope")
                return row
        finally:
            conn.close()

    def claim(self, alert_id: str, *, tenant_id: str, env_id: str, claimed_by: str,
              trace_id: str | None = None) -> dict[str, Any]:
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM alerts WHERE alert_id=%s FOR UPDATE", (alert_id,))
                raw = cur.fetchone()
                row = dict(raw) if raw else None
                if not row or row["tenant_id"] != tenant_id or row["env_id"] != env_id:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "alert not found in scope")
                if row["status"] == "CLOSED":
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "closed alert cannot be claimed")
                if row["status"] == "CLAIMED":
                    if row["claimed_by"] == claimed_by:
                        conn.commit()
                        return row
                    raise AppError(ErrorCode.FORBIDDEN, "alert already claimed by another user")
                now = now_db()
                cur.execute(
                    "UPDATE alerts SET status='CLAIMED', claimed_by=%s, claimed_at=%s "
                    "WHERE alert_id=%s AND status='OPEN'",
                    (claimed_by, now, alert_id),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "alert claim lost race")
                append_intel_audit(
                    conn, actor=claimed_by, action="alert_claim", target=alert_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "claimed_by": claimed_by,
                            "trace_id": trace_id},
                    role_code="operator", trace_id=trace_id,
                )
                updated = self._row(cur, alert_id)
                conn.commit()
                return updated or {}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def close(self, alert_id: str, *, tenant_id: str, env_id: str, actor: str,
              trace_id: str | None = None) -> dict[str, Any]:
        """Close only the alert row; source order/proposal tables are never touched."""
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM alerts WHERE alert_id=%s FOR UPDATE", (alert_id,))
                raw = cur.fetchone()
                row = dict(raw) if raw else None
                if not row or row["tenant_id"] != tenant_id or row["env_id"] != env_id:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "alert not found in scope")
                if row["status"] == "CLOSED":
                    conn.commit()
                    return row
                now = now_db()
                cur.execute(
                    "UPDATE alerts SET status='CLOSED', closed_at=%s WHERE alert_id=%s AND status<>'CLOSED'",
                    (now, alert_id),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "alert close lost race")
                append_intel_audit(
                    conn, actor=actor, action="alert_close", target=alert_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "previous_status": row["status"],
                            "trace_id": trace_id},
                    role_code="operator", trace_id=trace_id,
                )
                updated = self._row(cur, alert_id)
                conn.commit()
                return updated or {}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()