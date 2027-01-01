# -*- coding: utf-8 -*-
"""M23 synthetic own-product profile loader (selling points only; demo data)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.rules.common import to_local_naive_datetime

DEFAULT_OWN_PROFILE_PATH = (
    Path(__file__).resolve().parents[2] / "app" / "fixtures" / "market" / "m23_demo_own_product_profiles.json"
)
PROFILE_SCHEMA_VERSION = "1.0"
PROFILE_SOURCE_TYPE = "DEMO_OWN_PRODUCT_PROFILE"

_SKU_RE = re.compile(r"^SKU-[A-Z0-9-]+$")
_TOP_REQUIRED = {
    "schema_version", "snapshot_id", "tenant_id", "env_id", "as_of",
    "source_type", "is_demo", "source_note", "profiles",
}


def _fail(message: str) -> None:
    raise AppError(ErrorCode.DATA_INCOMPLETE, f"invalid own product profiles: {message}")


def _not_found() -> None:
    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "own product profiles not found for tenant/environment")


def _require_non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{field} must be a non-empty string")
    return value.strip()


def _validate_profile(sku_id: str, profile: Any) -> None:
    if not isinstance(profile, dict):
        _fail(f"profile {sku_id} must be an object")
    points = profile.get("selling_points")
    if not isinstance(points, list) or not points:
        _fail(f"profile {sku_id} selling_points must be a non-empty list")
    if len(points) > 8:
        _fail(f"profile {sku_id} selling_points exceeds 8 items")
    seen: set[str] = set()
    for point in points:
        text = _require_non_empty_str(point, f"profile {sku_id} selling_point")
        if len(text) > 40:
            _fail(f"profile {sku_id} selling_point is too long")
        if "http://" in text or "https://" in text:
            _fail(f"profile {sku_id} selling_point must not contain external URL")
        if text in seen:
            _fail(f"profile {sku_id} has duplicate selling_point: {text}")
        seen.add(text)


def validate_own_profiles(data: Any) -> dict[str, Any]:
    """Strictly validate the synthetic own profile fixture; returns the same dict."""
    if not isinstance(data, dict):
        _fail("root must be an object")
    missing = sorted(_TOP_REQUIRED - set(data.keys()))
    if missing:
        if set(missing) & {"tenant_id", "env_id"}:
            _not_found()
        _fail(f"missing required fields: {','.join(missing)}")
    if data.get("schema_version") != PROFILE_SCHEMA_VERSION:
        _fail(f"schema_version must be {PROFILE_SCHEMA_VERSION}")
    _require_non_empty_str(data.get("snapshot_id"), "snapshot_id")
    tenant_id = data.get("tenant_id")
    env_id = data.get("env_id")
    if not isinstance(tenant_id, str) or not tenant_id.strip() or not isinstance(env_id, str) or not env_id.strip():
        _not_found()
    try:
        to_local_naive_datetime(_require_non_empty_str(data.get("as_of"), "as_of"))
    except (TypeError, ValueError):
        _fail("as_of must be a valid datetime")
    if data.get("source_type") != PROFILE_SOURCE_TYPE:
        _fail(f"source_type must be {PROFILE_SOURCE_TYPE}")
    if data.get("is_demo") is not True:
        _fail("is_demo must be true")
    _require_non_empty_str(data.get("source_note"), "source_note")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        _fail("profiles must be a non-empty object")
    for sku_id, profile in profiles.items():
        if not isinstance(sku_id, str) or not _SKU_RE.match(sku_id):
            _fail("profile sku_id has invalid format")
        _validate_profile(sku_id, profile)
    return data


class OwnProductProfileLoader:
    """Loads synthetic own selling-point profiles for tenant/env isolation."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else DEFAULT_OWN_PROFILE_PATH

    def load(self, *, tenant_id: str, env_id: str) -> dict[str, Any]:
        if not tenant_id or not env_id or not isinstance(tenant_id, str) or not isinstance(env_id, str):
            _not_found()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "own product profiles file is missing or unreadable") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "own product profiles JSON is invalid") from exc
        validate_own_profiles(data)
        if data["tenant_id"] != tenant_id or data["env_id"] != env_id:
            _not_found()
        return data
