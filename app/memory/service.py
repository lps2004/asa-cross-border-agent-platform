# -*- coding: utf-8 -*-
"""M6 memory: separated TASK/PREFERENCE, user-confirmed preferences, scope/expiry/revoke."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, parse_iso_to_db

_SENSITIVE_KEYS = (
    "inventory", "stock", "profit", "margin", "buyer", "customer_name", "email", "phone", "address",
    "库存", "利润", "买家", "邮箱", "手机", "地址",
)


def _now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _to_db_dt(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None)
    return parse_iso_to_db(value)


def _contains_sensitive(content: Any) -> bool:
    raw = json.dumps(content, ensure_ascii=False).lower()
    return any(k.lower() in raw for k in _SENSITIVE_KEYS)


class MemoryService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _conn(self, autocommit: bool = True):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        value = out.get("content_json")
        if isinstance(value, str):
            out["content_json"] = json.loads(value)
        return out

    @staticmethod
    def _guard_actor(actor_type: str) -> None:
        if str(actor_type).lower() in {"model", "assistant", "agent", "llm"}:
            raise AppError(ErrorCode.FORBIDDEN, "model is read-only and cannot write memory or preferences")

    def _insert(
        self, *, tenant_id: str, env_id: str, user_id: str, scope_kind: str,
        content: dict[str, Any], expires_at: datetime | str | None, actor: str,
        actor_type: str, trace_id: str | None, action: str,
    ) -> dict[str, Any]:
        self._guard_actor(actor_type)
        if not isinstance(content, dict) or not content:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "content must be a non-empty object")
        expiry = _to_db_dt(expires_at)
        if scope_kind == "PREFERENCE":
            if "confirmed" not in content:
                content = dict(content, confirmed=False)
            if content.get("confirmed") is True and actor != user_id:
                raise AppError(ErrorCode.FORBIDDEN, "only the user can confirm a preference")
            if expiry is None and _contains_sensitive(content):
                raise AppError(
                    ErrorCode.INVALID_ARGUMENT,
                    "sensitive inventory/profit/buyer data cannot be stored as permanent preference",
                )
        memory_id = make_id("MEM-", tenant_id, env_id, user_id, scope_kind, time.time_ns())
        now = _now_naive()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO memory_items (memory_id, tenant_id, env_id, user_id, scope_kind, "
                    "content_json, expires_at, revoked_at, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,NULL,%s)",
                    (memory_id, tenant_id, env_id, user_id, scope_kind, canonical_json(content),
                     expiry, now),
                )
                append_intel_audit(
                    conn, actor=actor, action=action, target=memory_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "user_id": user_id,
                            "scope_kind": scope_kind, "content": content, "trace_id": trace_id},
                    role_code="memory", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(memory_id, tenant_id=tenant_id, env_id=env_id, user_id=user_id)

    def remember_task(
        self, *, tenant_id: str, env_id: str, user_id: str, content: dict[str, Any],
        expires_at: datetime | str | None = None, actor: str | None = None,
        actor_type: str = "user", trace_id: str | None = None,
    ) -> dict[str, Any]:
        return self._insert(
            tenant_id=tenant_id, env_id=env_id, user_id=user_id, scope_kind="TASK",
            content=content, expires_at=expires_at, actor=actor or user_id,
            actor_type=actor_type, trace_id=trace_id, action="memory_task_write",
        )

    def propose_preference(
        self, *, tenant_id: str, env_id: str, user_id: str, content: dict[str, Any],
        expires_at: datetime | str | None = None, actor: str | None = None,
        actor_type: str = "user", trace_id: str | None = None,
    ) -> dict[str, Any]:
        draft = dict(content, confirmed=False)
        return self._insert(
            tenant_id=tenant_id, env_id=env_id, user_id=user_id, scope_kind="PREFERENCE",
            content=draft, expires_at=expires_at, actor=actor or user_id,
            actor_type=actor_type, trace_id=trace_id, action="memory_preference_propose",
        )

    def confirm_preference(
        self, memory_id: str, *, tenant_id: str, env_id: str, user_id: str,
        confirmed_by: str, actor_type: str = "user", trace_id: str | None = None,
    ) -> dict[str, Any]:
        self._guard_actor(actor_type)
        if confirmed_by != user_id:
            raise AppError(ErrorCode.FORBIDDEN, "preference can only be confirmed by its owner")
        row = self.get(memory_id, tenant_id=tenant_id, env_id=env_id, user_id=user_id)
        if row["scope_kind"] != "PREFERENCE":
            raise AppError(ErrorCode.INVALID_ARGUMENT, "only PREFERENCE can be confirmed")
        content = dict(row["content_json"])
        content["confirmed"] = True
        content["confirmed_by"] = confirmed_by
        expiry = row.get("expires_at")
        if expiry is None and _contains_sensitive(content):
            raise AppError(
                ErrorCode.INVALID_ARGUMENT,
                "sensitive inventory/profit/buyer data cannot be confirmed as permanent preference",
            )
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE memory_items SET content_json=%s WHERE memory_id=%s AND tenant_id=%s "
                    "AND env_id=%s AND user_id=%s AND revoked_at IS NULL",
                    (canonical_json(content), memory_id, tenant_id, env_id, user_id),
                )
                append_intel_audit(
                    conn, actor=confirmed_by, action="memory_preference_confirm", target=memory_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "user_id": user_id,
                            "confirmed": True, "trace_id": trace_id},
                    role_code="memory", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(memory_id, tenant_id=tenant_id, env_id=env_id, user_id=user_id)

    def get(self, memory_id: str, *, tenant_id: str, env_id: str, user_id: str) -> dict[str, Any]:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM memory_items WHERE memory_id=%s AND tenant_id=%s AND env_id=%s AND user_id=%s",
                    (memory_id, tenant_id, env_id, user_id),
                )
                row = cur.fetchone()
                if not row:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "memory not found in scope")
                return self._decode(row)
        finally:
            conn.close()

    def list_effective(
        self, *, tenant_id: str, env_id: str, user_id: str, scope_kind: str | None = None,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Only active, non-expired, non-revoked rows; PREFERENCE additionally requires confirmed=true."""
        now_dt = _to_db_dt(now) if now is not None else _now_naive()
        sql = (
            "SELECT * FROM memory_items WHERE tenant_id=%s AND env_id=%s AND user_id=%s "
            "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > %s)"
        )
        params: list[Any] = [tenant_id, env_id, user_id, now_dt]
        if scope_kind is not None:
            sql += " AND scope_kind=%s"
            params.append(scope_kind)
        sql += " ORDER BY created_at, memory_id"
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                out = []
                for r in cur.fetchall():
                    row = self._decode(r)
                    if row["scope_kind"] == "PREFERENCE" and row["content_json"].get("confirmed") is not True:
                        continue
                    out.append(row)
                return out
        finally:
            conn.close()

    def revoke(
        self, memory_id: str, *, tenant_id: str, env_id: str, user_id: str,
        actor: str | None = None, actor_type: str = "user", trace_id: str | None = None,
    ) -> dict[str, Any]:
        self._guard_actor(actor_type)
        self.get(memory_id, tenant_id=tenant_id, env_id=env_id, user_id=user_id)
        now = _now_naive()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE memory_items SET revoked_at=%s WHERE memory_id=%s AND tenant_id=%s "
                    "AND env_id=%s AND user_id=%s AND revoked_at IS NULL",
                    (now, memory_id, tenant_id, env_id, user_id),
                )
                append_intel_audit(
                    conn, actor=actor or user_id, action="memory_revoke", target=memory_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "user_id": user_id,
                            "trace_id": trace_id},
                    role_code="memory", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(memory_id, tenant_id=tenant_id, env_id=env_id, user_id=user_id)