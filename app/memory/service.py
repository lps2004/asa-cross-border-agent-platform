# -*- coding: utf-8 -*-
"""M6 memory: separated TASK/PREFERENCE, user-confirmed preferences, scope/expiry/revoke."""
from __future__ import annotations

import copy
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, parse_iso_to_db, sha256_hex

MAX_PREFERENCE_TTL_DAYS = 90
_CACHE_LIMIT = 256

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
        self._effective_cache: dict[tuple[Any, ...], list[dict[str, Any]]] = {}

    def _conn(self, autocommit: bool = True):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    def _auth_fingerprint(self, tenant_id: str, user_id: str) -> str | None:
        """Fingerprint of active status + exact grants; permission changes invalidate preferences."""
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM users WHERE tenant_id=%s AND user_id=%s",
                    (tenant_id, user_id),
                )
                user = cur.fetchone()
                if not user or user.get("status") != "ACTIVE":
                    return None
                cur.execute(
                    "SELECT role_code, shop_id, warehouse_id, customer_id FROM user_grants "
                    "WHERE tenant_id=%s AND user_id=%s "
                    "ORDER BY role_code, shop_id, warehouse_id, customer_id",
                    (tenant_id, user_id),
                )
                grants = [
                    [
                        row.get("role_code"),
                        row.get("shop_id"),
                        row.get("warehouse_id"),
                        row.get("customer_id"),
                    ]
                    for row in cur.fetchall()
                ]
        finally:
            conn.close()
        payload = {"status": "ACTIVE", "grants": grants}
        return sha256_hex(canonical_json(payload))

    def _invalidate_cache(
        self, tenant_id: str | None = None, env_id: str | None = None, user_id: str | None = None,
    ) -> None:
        if tenant_id is None:
            self._effective_cache.clear()
            return
        for key in list(self._effective_cache):
            if (
                key[0] == tenant_id
                and (env_id is None or key[1] == env_id)
                and (user_id is None or key[2] == user_id)
            ):
                self._effective_cache.pop(key, None)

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
        now = _now_naive()
        fingerprint: str | None = None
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
            max_expiry = now + timedelta(days=MAX_PREFERENCE_TTL_DAYS)
            if expiry is None:
                expiry = max_expiry
            elif expiry > max_expiry:
                raise AppError(
                    ErrorCode.INVALID_ARGUMENT,
                    f"preference expiry cannot exceed {MAX_PREFERENCE_TTL_DAYS} days",
                )
            fingerprint = self._auth_fingerprint(tenant_id, user_id)
            if fingerprint is None:
                raise AppError(ErrorCode.FORBIDDEN, "unknown or inactive user cannot store preferences")
            content = dict(content, _auth_fingerprint=fingerprint)
        memory_id = make_id("MEM-", tenant_id, env_id, user_id, scope_kind, time.time_ns())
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
        self._invalidate_cache(tenant_id, env_id, user_id)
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
        now = _now_naive()
        if expiry is None and _contains_sensitive(content):
            raise AppError(
                ErrorCode.INVALID_ARGUMENT,
                "sensitive inventory/profit/buyer data cannot be confirmed as permanent preference",
            )
        max_expiry = now + timedelta(days=MAX_PREFERENCE_TTL_DAYS)
        if expiry is None:
            expiry = max_expiry
        elif expiry > max_expiry:
            raise AppError(
                ErrorCode.INVALID_ARGUMENT,
                f"preference expiry cannot exceed {MAX_PREFERENCE_TTL_DAYS} days",
            )
        fingerprint = self._auth_fingerprint(tenant_id, user_id)
        if fingerprint is None:
            raise AppError(ErrorCode.FORBIDDEN, "unknown or inactive user cannot confirm preferences")
        content["_auth_fingerprint"] = fingerprint
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE memory_items SET content_json=%s, expires_at=%s "
                    "WHERE memory_id=%s AND tenant_id=%s AND env_id=%s AND user_id=%s "
                    "AND revoked_at IS NULL",
                    (canonical_json(content), expiry, memory_id, tenant_id, env_id, user_id),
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
        self._invalidate_cache(tenant_id, env_id, user_id)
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
        """Only active, non-expired, non-revoked rows; PREFERENCE additionally requires confirmed=true.

        Preferences are fingerprinted with the owner's active grants; a permission
        change makes old preferences ineffective immediately. Results are cached
        per effective fingerprint and invalidated on writes/revoke.
        """
        fingerprint = self._auth_fingerprint(tenant_id, user_id)
        if fingerprint is None:
            return []
        now_dt = _to_db_dt(now) if now is not None else None
        use_cache = now_dt is None
        cache_key = (tenant_id, env_id, user_id, scope_kind, fingerprint)
        if use_cache and cache_key in self._effective_cache:
            return copy.deepcopy(self._effective_cache[cache_key])
        filter_now = now_dt if now_dt is not None else _now_naive()
        sql = (
            "SELECT * FROM memory_items WHERE tenant_id=%s AND env_id=%s AND user_id=%s "
            "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > %s)"
        )
        params: list[Any] = [tenant_id, env_id, user_id, filter_now]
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
                    if row["scope_kind"] == "PREFERENCE":
                        if row["content_json"].get("confirmed") is not True:
                            continue
                        if row["content_json"].get("_auth_fingerprint") != fingerprint:
                            continue
                    out.append(row)
        finally:
            conn.close()
        if use_cache:
            if len(self._effective_cache) >= _CACHE_LIMIT:
                self._effective_cache.clear()
            self._effective_cache[cache_key] = copy.deepcopy(out)
        return out

    def pending_gaps(
        self, *, tenant_id: str, env_id: str, user_id: str,
        gaps: list[str] | tuple[str, ...], task_key: str | None = None,
        now: datetime | None = None,
    ) -> list[str]:
        """Resume helper: skip gaps already marked fulfilled in effective TASK memory."""
        effective = self.list_effective(
            tenant_id=tenant_id, env_id=env_id, user_id=user_id, scope_kind="TASK", now=now,
        )
        fulfilled: set[str] = set()
        for item in effective:
            content = item.get("content_json") or {}
            if task_key is not None and content.get("resume_key") not in (None, task_key):
                continue
            for field in ("fulfilled_gaps", "satisfied_gaps"):
                values = content.get(field) or []
                if isinstance(values, list):
                    fulfilled.update(str(v) for v in values)
        return [str(gap) for gap in gaps if str(gap) not in fulfilled]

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
        self._invalidate_cache(tenant_id, env_id, user_id)
        return self.get(memory_id, tenant_id=tenant_id, env_id=env_id, user_id=user_id)