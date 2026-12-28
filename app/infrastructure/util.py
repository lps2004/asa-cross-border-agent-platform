# -*- coding: utf-8 -*-
"""Deterministic hashing/id/datetime helpers for M1 data platform."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256_hex(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def make_id(prefix: str, *parts: Any) -> str:
    digest = sha256_hex("|".join(str(p) for p in parts))[:20]
    return f"{prefix}{digest}"[:24]


def now_db() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def parse_iso_to_db(value: str | None) -> datetime | None:
    """Parse ISO-8601 wall time into MySQL DATETIME (naive wall-clock)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=None)


def format_db_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]