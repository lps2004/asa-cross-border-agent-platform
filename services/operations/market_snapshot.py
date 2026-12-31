# -*- coding: utf-8 -*-
"""M22 demo market snapshot loader with strict validation and tenant/env isolation."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.rules.common import to_local_naive_datetime

DEFAULT_MARKET_SNAPSHOT_PATH = (
    Path(__file__).resolve().parents[2] / "app" / "fixtures" / "market" / "m22_demo_market_snapshot.json"
)
SNAPSHOT_SCHEMA_VERSION = "1.0"
SNAPSHOT_SOURCE_TYPE = "DEMO_PUBLIC_SNAPSHOT"
OFFER_DATA_ORIGIN = "DEMO_SYNTHETIC"
SNAPSHOT_CURRENCY = "USD"

_OFFER_ID_RE = re.compile(r"^OFR-[A-Z0-9-]+$")
_TOP_REQUIRED = {
    "schema_version", "snapshot_id", "tenant_id", "env_id", "as_of", "collected_at",
    "source_type", "is_demo", "currency", "source_note", "offers",
}
_OFFER_REQUIRED = {
    "offer_id", "warehouse_id", "platform_label", "competitor_name", "title", "category",
    "matched_sku_id", "price_cents", "estimated_landed_cost_cents", "rating", "review_count",
    "promo_flag", "source_ref", "collected_at", "data_origin",
}


def _fail(message: str) -> None:
    raise AppError(ErrorCode.DATA_INCOMPLETE, f"invalid market snapshot: {message}")


def _not_found() -> None:
    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "market snapshot not found for tenant/environment")


def _require_non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{field} must be a non-empty string")
    return value.strip()


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{field} must be an integer")
    return value


def _require_datetime_str(value: Any, field: str) -> str:
    text = _require_non_empty_str(value, field)
    try:
        to_local_naive_datetime(text)
    except (TypeError, ValueError):
        _fail(f"{field} must be a valid datetime")
    return text


def _validate_offer(offer: Any, seen_ids: set[str]) -> None:
    if not isinstance(offer, dict):
        _fail("offer must be an object")
    missing = sorted(_OFFER_REQUIRED - set(offer.keys()))
    if missing:
        _fail(f"offer missing required fields: {','.join(missing)}")
    offer_id = _require_non_empty_str(offer.get("offer_id"), "offer.offer_id")
    if not _OFFER_ID_RE.match(offer_id):
        _fail("offer.offer_id has invalid format")
    if offer_id in seen_ids:
        _fail(f"duplicate offer_id: {offer_id}")
    seen_ids.add(offer_id)
    _require_non_empty_str(offer.get("warehouse_id"), "offer.warehouse_id")
    _require_non_empty_str(offer.get("platform_label"), "offer.platform_label")
    _require_non_empty_str(offer.get("competitor_name"), "offer.competitor_name")
    _require_non_empty_str(offer.get("title"), "offer.title")
    _require_non_empty_str(offer.get("category"), "offer.category")
    matched = offer.get("matched_sku_id")
    if matched is not None:
        _require_non_empty_str(matched, "offer.matched_sku_id")
    price = _require_int(offer.get("price_cents"), "offer.price_cents")
    if price <= 0:
        _fail("offer.price_cents must be > 0")
    cost = _require_int(offer.get("estimated_landed_cost_cents"), "offer.estimated_landed_cost_cents")
    if cost <= 0:
        _fail("offer.estimated_landed_cost_cents must be > 0")
    rating = offer.get("rating")
    if isinstance(rating, bool) or not isinstance(rating, (int, float)) or not 0 <= float(rating) <= 5:
        _fail("offer.rating must be a number between 0 and 5")
    reviews = _require_int(offer.get("review_count"), "offer.review_count")
    if reviews < 0:
        _fail("offer.review_count must be >= 0")
    if not isinstance(offer.get("promo_flag"), bool):
        _fail("offer.promo_flag must be a boolean")
    source_ref = _require_non_empty_str(offer.get("source_ref"), "offer.source_ref")
    if not source_ref.startswith("demo://") or "http://" in source_ref or "https://" in source_ref:
        _fail("offer.source_ref must be a demo:// reference without external URL")
    if offer.get("data_origin") != OFFER_DATA_ORIGIN:
        _fail(f"offer.data_origin must be {OFFER_DATA_ORIGIN}")
    _require_datetime_str(offer.get("collected_at"), "offer.collected_at")


def validate_market_snapshot(data: Any) -> dict[str, Any]:
    """Strictly validate demo market snapshot structure; returns the same dict."""
    if not isinstance(data, dict):
        _fail("root must be an object")
    missing = sorted(_TOP_REQUIRED - set(data.keys()))
    if missing:
        # tenant/env absence is treated as snapshot unavailable rather than leaking structural detail.
        if set(missing) & {"tenant_id", "env_id"}:
            _not_found()
        _fail(f"missing required fields: {','.join(missing)}")
    if data.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        _fail(f"schema_version must be {SNAPSHOT_SCHEMA_VERSION}")
    _require_non_empty_str(data.get("snapshot_id"), "snapshot_id")
    tenant_id = data.get("tenant_id")
    env_id = data.get("env_id")
    if not isinstance(tenant_id, str) or not tenant_id.strip() or not isinstance(env_id, str) or not env_id.strip():
        _not_found()
    _require_datetime_str(data.get("as_of"), "as_of")
    _require_datetime_str(data.get("collected_at"), "collected_at")
    if data.get("source_type") != SNAPSHOT_SOURCE_TYPE:
        _fail(f"source_type must be {SNAPSHOT_SOURCE_TYPE}")
    if data.get("is_demo") is not True:
        _fail("is_demo must be true")
    if data.get("currency") != SNAPSHOT_CURRENCY:
        _fail(f"currency must be {SNAPSHOT_CURRENCY}")
    _require_non_empty_str(data.get("source_note"), "source_note")
    offers = data.get("offers")
    if not isinstance(offers, list) or not offers:
        _fail("offers must be a non-empty list")
    seen_ids: set[str] = set()
    for offer in offers:
        _validate_offer(offer, seen_ids)
    return data


class MarketSnapshotLoader:
    """Loads the synthetic demo market snapshot from a configured JSON path."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else DEFAULT_MARKET_SNAPSHOT_PATH

    def load(self, *, tenant_id: str, env_id: str) -> dict[str, Any]:
        if not tenant_id or not env_id or not isinstance(tenant_id, str) or not isinstance(env_id, str):
            _not_found()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "market snapshot file is missing or unreadable") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "market snapshot JSON is invalid") from exc
        validate_market_snapshot(data)
        if data["tenant_id"] != tenant_id or data["env_id"] != env_id:
            _not_found()
        return data
