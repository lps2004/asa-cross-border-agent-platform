# -*- coding: utf-8 -*-
"""Snapshot hash helpers for frozen inventory snapshot schemas.

Schema 1 is the canonical M0 snapshot format (three quantity fields per SKU).
Schema 2 is the M16 read-only WMS snapshot format (stock buckets, inbound
batches, receiving facts). Existing schema-1 rows keep their original hash
computation; schema-2 rows include all warehouse read facts.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from app.infrastructure.util import canonical_json, format_db_iso, sha256_hex


def _int(value: Any) -> int:
    return int(value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        if hasattr(value, "hour"):
            return format_db_iso(value)
        return value.isoformat()
    return str(value)


def snapshot_payload_v1(
    snapshot_version: int,
    as_of: str,
    items: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "snapshot_version": int(snapshot_version),
        "as_of": as_of,
        "items": [
            {
                "sku_id": row["sku_id"],
                "on_hand_qty": _int(row["on_hand_qty"]),
                "in_transit_qty": _int(row["in_transit_qty"]),
                "reserved_qty": _int(row["reserved_qty"]),
            }
            for row in sorted(items, key=lambda r: r["sku_id"])
        ],
    }


def snapshot_hash_v1(
    snapshot_version: int,
    as_of: str,
    items: Iterable[Mapping[str, Any]],
) -> str:
    return sha256_hex(canonical_json(snapshot_payload_v1(snapshot_version, as_of, items)))


def snapshot_payload_v2(
    snapshot_version: int,
    as_of: str,
    items: Iterable[Mapping[str, Any]],
    batches: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "snapshot_version": int(snapshot_version),
        "snapshot_schema": 2,
        "as_of": as_of,
        "items": [
            {
                "sku_id": row["sku_id"],
                "on_hand_qty": _int(row["on_hand_qty"]),
                "in_transit_qty": _int(row["in_transit_qty"]),
                "reserved_qty": _int(row["reserved_qty"]),
                "frozen_qty": _int(row.get("frozen_qty", 0)),
                "unusable_qty": _int(row.get("unusable_qty", 0)),
            }
            for row in sorted(items, key=lambda r: r["sku_id"])
        ],
        "inbound_batches": [
            {
                "batch_id": row["batch_id"],
                "sku_id": row["sku_id"],
                "warehouse_id": row["warehouse_id"],
                "qty": _int(row["qty"]),
                "eta_date": _iso(row["eta_date"]),
                "transport_mode": row.get("transport_mode"),
                "source_ref": row.get("source_ref"),
                "status": row.get("status") or "IN_TRANSIT",
            }
            for row in sorted(batches, key=lambda r: r["batch_id"])
        ],
        "receipt_facts": [
            {
                "receipt_id": row["receipt_id"],
                "sku_id": row["sku_id"],
                "warehouse_id": row["warehouse_id"],
                "purchase_order_ref": row.get("purchase_order_ref"),
                "expected_qty": _int(row["expected_qty"]),
                "received_qty": _int(row["received_qty"]),
                "qualified_qty": _int(row["qualified_qty"]),
                "inspection_status": row["inspection_status"],
                "source_ref": row.get("source_ref"),
                "source_updated_at": _iso(row.get("source_updated_at")),
            }
            for row in sorted(receipts, key=lambda r: r["receipt_id"])
        ],
    }


def snapshot_hash_v2(
    snapshot_version: int,
    as_of: str,
    items: Iterable[Mapping[str, Any]],
    batches: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
) -> str:
    return sha256_hex(
        canonical_json(snapshot_payload_v2(snapshot_version, as_of, items, batches, receipts))
    )