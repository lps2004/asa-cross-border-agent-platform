# -*- coding: utf-8 -*-
"""M18 HTTP idempotency middleware.

Only write requests under /api/v1/* carrying an ``Idempotency-Key`` header are tracked.
Scope = principal + method + path + key; body SHA-256 detects same-key/different-body reuse.
Completed JSON responses replay the original status/body; processing conflicts return 409.
This is HTTP-level duplicate suppression and intentionally does not replace change_id or
connector idempotency keys.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import timedelta
from typing import Any

from app.domain.errors import AppError
from app.identity.auth import auth_mode, decode_access_token
from app.infrastructure.db import business_connect
from app.infrastructure.util import now_db, sha256_hex

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
TTL_HOURS = 24
MAX_BODY_BYTES = 2 * 1024 * 1024
logger = logging.getLogger("asa.idempotency")


def _headers(scope: dict[str, Any]) -> dict[str, str]:
    return {
        k.decode("latin-1").lower(): v.decode("latin-1")
        for k, v in scope.get("headers") or []
    }


def _principal_from(scope: dict[str, Any], headers: dict[str, str]) -> tuple[str, str, str] | None:
    if auth_mode() == "jwt":
        auth = (headers.get("authorization") or "").strip()
        if not auth.lower().startswith("bearer "):
            return None
        try:
            claims = decode_access_token(auth.split(" ", 1)[1].strip())
        except AppError:
            return None
        return str(claims["tenant_id"]), str(claims["env_id"]), str(claims["sub"])
    tenant = (headers.get("x-tenant-id") or "").strip()
    env = (headers.get("x-environment-id") or "").strip()
    user = (headers.get("x-user-id") or "").strip()
    if not tenant or not env or not user:
        return None
    return tenant, env, user


def _trace_id(scope: dict[str, Any], headers: dict[str, str]) -> str:
    return headers.get("x-trace-id") or uuid.uuid4().hex[:16]


async def _send_json(send, *, status: int, content: bytes, trace_id: str, extra: dict[str, str] | None = None) -> None:
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(content)).encode("ascii")),
        (b"x-trace-id", trace_id.encode("ascii")),
    ]
    for key, value in (extra or {}).items():
        headers.append((key.lower().encode("latin-1"), value.encode("latin-1")))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": content, "more_body": False})


def _error_content(code: str, message: str, trace_id: str) -> bytes:
    return json.dumps({"error_code": code, "message": message, "trace_id": trace_id}, ensure_ascii=False).encode("utf-8")


class IdempotencyMiddleware:
    def __init__(self, app):  # noqa: ANN001
        self.app = app

    def _control_database(self, scope: dict[str, Any]) -> str | None:
        app = scope.get("app")
        state = getattr(app, "state", None) if app is not None else None
        return getattr(state, "control_database", None) if state is not None else None

    def _begin(self, *, control_db: str | None, tenant: str, env: str, user: str, method: str, path: str,
               key: str, body_hash: str) -> tuple[str, dict[str, Any] | None]:
        scope_key = sha256_hex(f"{tenant}|{env}|{user}|{method}|{path}|{key}")
        now = now_db()
        expires_at = now + timedelta(hours=TTL_HOURS)
        conn = business_connect("control", control_db, autocommit=False, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                for _ in range(3):
                    cur.execute(
                        "DELETE FROM idempotency_records WHERE scope_key=%s AND expires_at<=%s",
                        (scope_key, now),
                    )
                    conn.commit()
                    cur.execute(
                        "INSERT IGNORE INTO idempotency_records (scope_key, tenant_id, env_id, principal_id, "
                        " method, path, idempotency_key, request_hash, status, created_at, updated_at, expires_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'PROCESSING',%s,%s,%s)",
                        (scope_key, tenant, env, user, method, path[:255], key, body_hash, now, now, expires_at),
                    )
                    inserted = cur.rowcount == 1
                    conn.commit()
                    if inserted:
                        return "new", None
                    cur.execute("SELECT * FROM idempotency_records WHERE scope_key=%s", (scope_key,))
                    row = cur.fetchone()
                    if row is not None:
                        return "existing", row
                return "skip", None
        finally:
            conn.close()

    def _complete(self, scope_key: str, status_code: int, body_text: str, control_db: str | None = None) -> None:
        conn = business_connect("control", control_db, autocommit=False, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE idempotency_records SET status='COMPLETED', response_status=%s, "
                    " response_body=%s, updated_at=%s WHERE scope_key=%s AND status='PROCESSING'",
                    (status_code, body_text, now_db(), scope_key),
                )
            conn.commit()
        finally:
            conn.close()

    def _release(self, scope_key: str, control_db: str | None = None) -> None:
        try:
            conn = business_connect("control", control_db, autocommit=False, dict_cursor=True)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM idempotency_records WHERE scope_key=%s AND status='PROCESSING'",
                        (scope_key,),
                    )
                conn.commit()
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - release must never mask original failure
            logger.exception("idempotency_release_failed scope_key=%s", scope_key)

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:  # noqa: ANN001
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method") or "GET").upper()
        path = str(scope.get("path") or "")
        if (
            method not in WRITE_METHODS
            or not path.startswith("/api/v1/")
            or path.startswith("/api/v1/auth/")
        ):
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        if "idempotency-key" not in headers:
            await self.app(scope, receive, send)
            return
        raw_key = headers.get("idempotency-key") or ""
        trace_id = _trace_id(scope, headers)
        key = raw_key.strip()
        if not key or len(key) > 128:
            content = _error_content("INVALID_ARGUMENT", "Idempotency-Key must be 1-128 characters", trace_id)
            await _send_json(send, status=400, content=content, trace_id=trace_id)
            return

        # Buffer request body and provide a replayable receive channel downstream.
        chunks: list[bytes] = []
        disconnected = False
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
                break
            chunks.append(message.get("body", b"") or b"")
            if not message.get("more_body", False):
                break
        if disconnected:
            return
        body = b"".join(chunks)
        delivered = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        principal = _principal_from(scope, headers)
        if principal is None:
            await self.app(scope, replay_receive, send)
            return
        tenant, env, user = principal
        control_db = self._control_database(scope)
        body_hash = hashlib.sha256(body).hexdigest()
        try:
            outcome, record = self._begin(
                control_db=control_db, tenant=tenant, env=env, user=user, method=method, path=path, key=key,
                body_hash=body_hash,
            )
        except Exception:  # noqa: BLE001 - idempotency store failure must not blackhole the API
            logger.exception("idempotency_begin_failed path=%s", path)
            outcome, record = "skip", None
        if outcome == "skip" or (outcome == "existing" and record is None):
            await self.app(scope, replay_receive, send)
            return
        if outcome == "existing":
            if record.get("request_hash") != body_hash:
                content = _error_content(
                    "IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with a different request body", trace_id,
                )
                await _send_json(send, status=409, content=content, trace_id=trace_id)
                return
            if record.get("status") == "PROCESSING":
                content = _error_content(
                    "IDEMPOTENCY_IN_PROGRESS", "request with this Idempotency-Key is still processing", trace_id,
                )
                await _send_json(send, status=409, content=content, trace_id=trace_id)
                return
            stored_body = record.get("response_body")
            if stored_body is not None:
                await _send_json(
                    send, status=int(record.get("response_status") or 200),
                    content=str(stored_body).encode("utf-8"), trace_id=trace_id,
                    extra={"Idempotency-Replayed": "true"},
                )
            else:
                await self.app(scope, replay_receive, send)
            return

        # New processing record: capture downstream response and persist if JSON & non-5xx.
        scope_key = sha256_hex(f"{tenant}|{env}|{user}|{method}|{path}|{key}")
        captured: list[dict[str, Any]] = []

        async def capture_send(message: dict[str, Any]) -> None:
            captured.append(message)

        try:
            await self.app(scope, replay_receive, capture_send)
        except Exception:
            self._release(scope_key, control_db)
            raise
        if not captured or captured[0].get("type") != "http.response.start":
            self._release(scope_key, control_db)
            return
        start = captured[0]
        response_body = b"".join(
            m.get("body", b"") or b"" for m in captured[1:] if m.get("type") == "http.response.body"
        )
        status_code = int(start.get("status") or 500)
        response_headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start.get("headers") or []}
        content_type = response_headers.get("content-type", "")
        cacheable = (
            200 <= status_code < 500
            and "application/json" in content_type
            and len(response_body) <= MAX_BODY_BYTES
            and not any(m.get("more_body") for m in captured[1:])
        )
        if cacheable:
            try:
                self._complete(scope_key, status_code, response_body.decode("utf-8"), control_db)
            except Exception:  # noqa: BLE001
                logger.exception("idempotency_complete_failed scope_key=%s", scope_key)
                self._release(scope_key, control_db)
        else:
            self._release(scope_key, control_db)
        for message in captured:
            await send(message)
