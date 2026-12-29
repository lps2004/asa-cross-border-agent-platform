# -*- coding: utf-8 -*-
"""Central audit redaction and append-only intel.audit_log writer (M5)."""
from __future__ import annotations

from typing import Any

from app.infrastructure.util import canonical_json, now_db

SENSITIVE_KEY_PARTS: tuple[str, ...] = (
    "secret", "token", "password", "api_key", "apikey", "email", "phone", "recipient",
    "customer_name", "address", "credential", "authorization", "detail",
)
REDACTED = "[REDACTED]"


def is_sensitive_key(key: Any) -> bool:
    name = str(key).strip().lower()
    if name == "trace_id":
        return False
    return any(part in name for part in SENSITIVE_KEY_PARTS)


def sanitize_audit(value: Any, key: Any = None) -> Any:
    """Recursively redact sensitive keys while preserving trace_id and structural data."""
    if key is not None and is_sensitive_key(key):
        return REDACTED
    if isinstance(value, dict):
        return {
            str(k): (REDACTED if is_sensitive_key(k) else sanitize_audit(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_audit(item) for item in value]
    return value


def append_intel_audit(
    conn,
    *,
    actor: str,
    action: str,
    target: str,
    detail: dict[str, Any] | None = None,
    role_code: str | None = None,
    trace_id: str | None = None,
) -> None:
    """Append one redacted row using the caller's transaction/connection."""
    payload = sanitize_audit(detail or {})
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit_log (at, actor, role_code, action, target, detail_json, trace_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                now_db(), str(actor), role_code, str(action), str(target)[:120],
                canonical_json(payload), trace_id,
            ),
        )