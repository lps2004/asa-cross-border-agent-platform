# -*- coding: utf-8 -*-
"""Build an immutable schema-2 inventory snapshot from a read-only WMS connector.

M16 scope: read WMS inventory / warehouses / inbound_batches / receipts, validate
facts strictly, and append a new snapshot version. No WMS write action is ever
performed, and existing snapshot versions are never modified.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.connectors.capabilities import CONNECTOR_CAPABILITIES
from app.connectors.ports import ConnectorPort, ConnectorRecord
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import format_db_iso, now_db
from app.rules.common import to_local_date, to_local_naive_datetime
from app.rules.replenishment_v4 import INSPECTION_STATUSES
from app.rules.snapshot_hashes import snapshot_hash_v2

REQUIRED_WMS_DOMAINS = ("inventory", "warehouses", "inbound_batches", "receipts")


def _blocked(message: str) -> AppError:
    return AppError(ErrorCode.QUALITY_BLOCKED, message)


def _required_str(payload: dict[str, Any], key: str, label: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _blocked(f"{label} missing/invalid {key}")
    return value.strip()


def _required_int(payload: dict[str, Any], key: str, label: str, *, non_negative: bool = True) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise _blocked(f"{label} missing/invalid {key}")
    if non_negative and value < 0:
        raise _blocked(f"{label} {key} must be non-negative")
    return value


def _optional_int(payload: dict[str, Any], key: str, label: str) -> int:
    if key not in payload or payload.get(key) is None:
        return 0
    return _required_int(payload, key, label)


class WmsSnapshotBuilder:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def build_snapshot(
        self,
        tenant_id: str,
        env_id: str,
        *,
        as_of: datetime | str | None = None,
        adapter: ConnectorPort | None = None,
        source_system: str | None = None,
    ) -> dict[str, Any]:
        if not tenant_id or not env_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "tenant_id and env_id are required")
        if adapter is None:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "a WMS adapter is required")
        caps = adapter.capabilities()
        missing_domains = [
            d for d in REQUIRED_WMS_DOMAINS
            if d not in set((caps or {}).get("read_domains") or [])
        ]
        if missing_domains:
            raise AppError(
                ErrorCode.CONNECTOR_UNSUPPORTED,
                f"WMS adapter is missing read-only domains: {', '.join(missing_domains)}",
            )

        raw: dict[str, list[ConnectorRecord]] = {
            domain: list(adapter.read_domain(tenant_id, env_id, domain))
            for domain in REQUIRED_WMS_DOMAINS
        }

        # --- warehouses (remote side) -----------------------------------
        remote_warehouses: set[str] = set()
        for rec in raw["warehouses"]:
            payload = rec.payload if isinstance(rec.payload, dict) else {}
            wid = _required_str(payload, "warehouse_id", f"warehouse {rec.external_id}")
            if wid in remote_warehouses:
                raise _blocked(f"duplicate WMS warehouse_id: {wid}")
            remote_warehouses.add(wid)

        # --- inventory buckets ------------------------------------------
        items: list[dict[str, Any]] = []
        item_map: dict[str, dict[str, Any]] = {}
        for rec in raw["inventory"]:
            payload = rec.payload if isinstance(rec.payload, dict) else {}
            label = f"inventory {rec.external_id}"
            sku = _required_str(payload, "sku", label) if payload.get("sku") else _required_str(payload, "sku_id", label)
            warehouse_id = _required_str(payload, "warehouse_id", label)
            on_hand = _required_int(payload, "on_hand_qty", label)
            in_transit = _required_int(payload, "in_transit_qty", label)
            reserved = _required_int(payload, "reserved_qty", label)
            frozen = _optional_int(payload, "frozen_qty", label)
            unusable = _optional_int(payload, "unusable_qty", label)
            if reserved + frozen + unusable > on_hand:
                raise _blocked(
                    f"{label}: reserved_qty+frozen_qty+unusable_qty exceeds on_hand_qty"
                )
            if warehouse_id not in remote_warehouses:
                raise _blocked(f"{label}: warehouse {warehouse_id} not present in WMS warehouses")
            if sku in item_map:
                raise _blocked(f"duplicate WMS inventory record for SKU {sku}")
            item = {
                "sku_id": sku,
                "warehouse_id": warehouse_id,
                "on_hand_qty": on_hand,
                "in_transit_qty": in_transit,
                "reserved_qty": reserved,
                "frozen_qty": frozen,
                "unusable_qty": unusable,
            }
            items.append(item)
            item_map[sku] = item
        if not items:
            raise _blocked("WMS returned no inventory records")

        # --- inbound batches --------------------------------------------
        batches: list[dict[str, Any]] = []
        seen_batches: set[str] = set()
        for rec in raw["inbound_batches"]:
            payload = rec.payload if isinstance(rec.payload, dict) else {}
            label = f"inbound batch {rec.external_id}"
            batch_id = _required_str(payload, "batch_id", label) if payload.get("batch_id") else _required_str(payload, "id", label)
            if batch_id in seen_batches:
                raise _blocked(f"duplicate WMS inbound batch_id: {batch_id}")
            seen_batches.add(batch_id)
            sku = _required_str(payload, "sku_id", label) if payload.get("sku_id") else _required_str(payload, "sku", label)
            warehouse_id = _required_str(payload, "warehouse_id", label)
            qty = _required_int(payload, "qty", label)
            if qty <= 0:
                raise _blocked(f"{label}: qty must be positive")
            status = str(payload.get("status") or "IN_TRANSIT").strip().upper()
            if status != "IN_TRANSIT":
                raise _blocked(f"{label}: only IN_TRANSIT batches are accepted (got {status})")
            try:
                eta = to_local_date(str(payload.get("eta_date") or ""))
            except (ValueError, TypeError) as exc:
                raise _blocked(f"{label}: invalid eta_date") from exc
            inv = item_map.get(sku)
            if inv is None:
                raise _blocked(f"{label}: sku {sku} has no WMS inventory record")
            if inv["warehouse_id"] != warehouse_id:
                raise _blocked(f"{label}: warehouse {warehouse_id} mismatches inventory warehouse")
            batches.append({
                "batch_id": batch_id,
                "sku_id": sku,
                "warehouse_id": warehouse_id,
                "qty": qty,
                "eta_date": eta,
                "transport_mode": payload.get("transport_mode"),
                "source_ref": payload.get("source_ref"),
                "status": "IN_TRANSIT",
            })
        batches.sort(key=lambda b: b["batch_id"])

        # --- receiving / QC facts --------------------------------------
        receipts: list[dict[str, Any]] = []
        seen_receipts: set[str] = set()
        for rec in raw["receipts"]:
            payload = rec.payload if isinstance(rec.payload, dict) else {}
            label = f"receipt {rec.external_id}"
            receipt_id = _required_str(payload, "receipt_id", label) if payload.get("receipt_id") else _required_str(payload, "id", label)
            if receipt_id in seen_receipts:
                raise _blocked(f"duplicate WMS receipt_id: {receipt_id}")
            seen_receipts.add(receipt_id)
            sku = _required_str(payload, "sku_id", label) if payload.get("sku_id") else _required_str(payload, "sku", label)
            warehouse_id = _required_str(payload, "warehouse_id", label)
            if warehouse_id not in remote_warehouses:
                raise _blocked(f"{label}: warehouse {warehouse_id} not present in WMS warehouses")
            expected = _required_int(payload, "expected_qty", label)
            received = _required_int(payload, "received_qty", label)
            qualified = _required_int(payload, "qualified_qty", label)
            if qualified > received:
                raise _blocked(f"{label}: qualified_qty exceeds received_qty")
            status = str(payload.get("inspection_status") or "").strip().upper()
            if status not in INSPECTION_STATUSES:
                raise _blocked(f"{label}: invalid inspection_status {status!r}")
            updated_raw = payload.get("source_updated_at") or rec.source_updated_at
            updated_at: datetime | None = None
            if updated_raw:
                try:
                    updated_at = to_local_naive_datetime(updated_raw)
                except (ValueError, TypeError) as exc:
                    raise _blocked(f"{label}: invalid source_updated_at") from exc
            receipts.append({
                "receipt_id": receipt_id,
                "sku_id": sku,
                "warehouse_id": warehouse_id,
                "purchase_order_ref": payload.get("purchase_order_ref"),
                "expected_qty": expected,
                "received_qty": received,
                "qualified_qty": qualified,
                "inspection_status": status,
                "source_ref": payload.get("source_ref"),
                "source_updated_at": updated_at,
            })
        receipts.sort(key=lambda r: r["receipt_id"])

        # Resolve as_of: explicit argument wins; otherwise latest inventory record as_of.
        if as_of is not None:
            as_of_naive = to_local_naive_datetime(as_of)
        else:
            candidates = [r.as_of for r in raw["inventory"] if r.as_of]
            if not candidates:
                as_of_naive = now_db()
            else:
                try:
                    as_of_naive = max(to_local_naive_datetime(c) for c in candidates)
                except (ValueError, TypeError) as exc:
                    raise _blocked("inventory records carry invalid as_of") from exc

        resolved_source = source_system or (
            "wms_vendor_rest" if (caps or {}).get("adapter_type") == "vendor_rest" else "wms_sandbox"
        )
        source_ref = f"{resolved_source}:{tenant_id}:{env_id}"[:160]

        conn = business_connect("supply", self.database, autocommit=False, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT warehouse_id FROM warehouses")
                db_warehouses = {str(r["warehouse_id"]) for r in cur.fetchall()}
                cur.execute("SELECT sku_id, warehouse_id FROM skus")
                db_skus = {str(r["sku_id"]): str(r["warehouse_id"]) for r in cur.fetchall()}

                for item in items:
                    sku = item["sku_id"]
                    wid = item["warehouse_id"]
                    if wid not in db_warehouses:
                        raise _blocked(f"WMS inventory references unknown warehouse {wid}")
                    if sku not in db_skus:
                        raise _blocked(f"WMS inventory references unknown SKU {sku}")
                    if db_skus[sku] != wid:
                        raise _blocked(
                            f"WMS inventory warehouse {wid} mismatches SKU master warehouse {db_skus[sku]} for {sku}"
                        )
                for row in batches + receipts:
                    sku = row["sku_id"]
                    wid = row["warehouse_id"]
                    if wid not in db_warehouses:
                        raise _blocked(f"WMS fact references unknown warehouse {wid}")
                    if sku not in db_skus:
                        raise _blocked(f"WMS fact references unknown SKU {sku}")
                    if db_skus[sku] != wid:
                        raise _blocked(
                            f"WMS fact warehouse {wid} mismatches SKU master warehouse {db_skus[sku]} for {sku}"
                        )

                cur.execute("SELECT COALESCE(MAX(snapshot_version), 0) + 1 AS next_version FROM inventory_snapshots FOR UPDATE")
                version = int(cur.fetchone()["next_version"])
                frozen_as_of = format_db_iso(as_of_naive)
                snap_hash = snapshot_hash_v2(version, frozen_as_of, items, batches, receipts)
                cur.execute(
                    "INSERT INTO inventory_snapshots "
                    "(snapshot_version, as_of, snapshot_hash, snapshot_schema, source_system, source_ref, created_at) "
                    "VALUES (%s, %s, %s, 2, %s, %s, %s)",
                    (version, as_of_naive, snap_hash, resolved_source, source_ref, now_db()),
                )
                cur.executemany(
                    "INSERT INTO inventory_items "
                    "(snapshot_version, sku_id, on_hand_qty, in_transit_qty, reserved_qty, frozen_qty, unusable_qty) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            version, i["sku_id"], i["on_hand_qty"], i["in_transit_qty"],
                            i["reserved_qty"], i["frozen_qty"], i["unusable_qty"],
                        )
                        for i in items
                    ],
                )
                if batches:
                    cur.executemany(
                        "INSERT INTO inventory_inbound_batches "
                        "(snapshot_version, batch_id, sku_id, warehouse_id, qty, eta_date, "
                        " transport_mode, source_ref, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        [
                            (
                                version, b["batch_id"], b["sku_id"], b["warehouse_id"], b["qty"],
                                b["eta_date"], b["transport_mode"], b["source_ref"], b["status"],
                            )
                            for b in batches
                        ],
                    )
                if receipts:
                    cur.executemany(
                        "INSERT INTO inventory_receipt_facts "
                        "(snapshot_version, receipt_id, sku_id, warehouse_id, purchase_order_ref, "
                        " expected_qty, received_qty, qualified_qty, inspection_status, source_ref, source_updated_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        [
                            (
                                version, r["receipt_id"], r["sku_id"], r["warehouse_id"],
                                r["purchase_order_ref"], r["expected_qty"], r["received_qty"],
                                r["qualified_qty"], r["inspection_status"], r["source_ref"],
                                r["source_updated_at"],
                            )
                            for r in receipts
                        ],
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        return {
            "snapshot_version": version,
            "snapshot_schema": 2,
            "snapshot_hash": snap_hash,
            "as_of": frozen_as_of,
            "source_system": resolved_source,
            "source_ref": source_ref,
            "item_count": len(items),
            "batch_count": len(batches),
            "receipt_count": len(receipts),
            "warehouse_count": len({i["warehouse_id"] for i in items}),
            "frozen_qty_total": sum(i["frozen_qty"] for i in items),
            "unusable_qty_total": sum(i["unusable_qty"] for i in items),
        }