# -*- coding: utf-8 -*-
"""Seed/reset a dev-only v4 warehouse-read demo snapshot.

Creates inventory snapshot v2 (schema 2, never mutates canonical snapshot v1):
- SKU-1001: 40 units ETA 2027-01-20  -> LATE (arrives 17 days after Jan 3 stockout),
  frozen=2, unusable=1, and receiving/QC fact RCV-1001 (10/8/7 PARTIAL) -> BLOCKED
- SKU-1005: 10 units ETA 2027-01-02  -> ON_TIME, frozen=3, clean receipt RCV-1005
- SKU-1003: 20 units ETA 2026-12-25  -> OVERDUE (excluded, warning only)
- SKU-1007: in_transit_qty=5, no batch rows -> UNBATCHED residual (excluded)

Run before manual demo / Playwright E2E:
    python scripts/seed_demo_workflow.py
    python scripts/seed_demo_in_transit.py

Restore canonical snapshot v1 afterwards:
    python scripts/seed_demo_in_transit.py --restore

This script writes only the local dev supply database (never *_test) and only
touches snapshot_version=2 and its rows.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

import pymysql

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
for p in (str(SCRIPTS_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _env  # noqa: E402
from app.rules.snapshot_hashes import snapshot_hash_v2  # noqa: E402
from scripts import seed_supply  # noqa: E402

DEMO_SNAPSHOT_VERSION = 2
DEMO_FROZEN_OVERRIDES = {"SKU-1001": 2, "SKU-1005": 3}
DEMO_UNUSABLE_OVERRIDES = {"SKU-1001": 1}
DEMO_TRANSIT_OVERRIDES = {
    "SKU-1001": 40,
    "SKU-1005": 10,
    "SKU-1003": 20,
    "SKU-1007": 5,
}
DEMO_BATCHES = [
    {
        "batch_id": "B-1001-LATE", "sku_id": "SKU-1001", "warehouse_id": "WH-US-01",
        "qty": 40, "eta_date": date(2027, 1, 20), "transport_mode": "sea",
        "source_ref": "ASN-DEMO-1001", "status": "IN_TRANSIT",
    },
    {
        "batch_id": "B-1005-ON", "sku_id": "SKU-1005", "warehouse_id": "WH-US-01",
        "qty": 10, "eta_date": date(2027, 1, 2), "transport_mode": "air",
        "source_ref": "ASN-DEMO-1005", "status": "IN_TRANSIT",
    },
    {
        "batch_id": "B-1003-OLD", "sku_id": "SKU-1003", "warehouse_id": "WH-US-01",
        "qty": 20, "eta_date": date(2026, 12, 25), "transport_mode": "sea",
        "source_ref": "ASN-DEMO-1003", "status": "IN_TRANSIT",
    },
]
DEMO_RECEIPTS = [
    {
        "receipt_id": "RCV-1001", "sku_id": "SKU-1001", "warehouse_id": "WH-US-01",
        "purchase_order_ref": "PO-2026-1001", "expected_qty": 10, "received_qty": 8,
        "qualified_qty": 7, "inspection_status": "PARTIAL", "source_ref": "WMS-RCV-1001",
        "source_updated_at": datetime(2026, 12, 28, 9, 30, 0),
    },
    {
        "receipt_id": "RCV-1005", "sku_id": "SKU-1005", "warehouse_id": "WH-US-01",
        "purchase_order_ref": "PO-2026-1205", "expected_qty": 10, "received_qty": 10,
        "qualified_qty": 10, "inspection_status": "PASSED", "source_ref": "WMS-RCV-1005",
        "source_updated_at": datetime(2026, 12, 28, 9, 45, 0),
    },
]


def _connect(database: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
        database=database, charset="utf8mb4", autocommit=False,
    )


def _delete_demo_snapshot(cur) -> None:
    cur.execute("DELETE FROM inventory_receipt_facts WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))
    cur.execute("DELETE FROM inventory_inbound_batches WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))
    cur.execute("DELETE FROM inventory_items WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))
    cur.execute("DELETE FROM inventory_snapshots WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))


def seed_demo(dev_db: str) -> dict:
    conn = _connect(dev_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT sku_id, on_hand_qty, reserved_qty "
                "FROM inventory_items WHERE snapshot_version=1 ORDER BY sku_id"
            )
            rows = cur.fetchall()
            if len(rows) != len(seed_supply.INVENTORY_BY_SKU):
                raise RuntimeError(f"{dev_db}: canonical snapshot v1 missing/incomplete (rows={len(rows)})")
            _delete_demo_snapshot(cur)
            items = []
            for sku, on_hand, reserved in rows:
                on_hand = int(on_hand)
                reserved = int(reserved)
                frozen = DEMO_FROZEN_OVERRIDES.get(sku, 0)
                unusable = DEMO_UNUSABLE_OVERRIDES.get(sku, 0)
                if reserved + frozen + unusable > on_hand:
                    raise RuntimeError(f"{dev_db}: demo buckets exceed on_hand for {sku}")
                items.append({
                    "sku_id": sku,
                    "on_hand_qty": on_hand,
                    "in_transit_qty": int(DEMO_TRANSIT_OVERRIDES.get(sku, 0)),
                    "reserved_qty": reserved,
                    "frozen_qty": frozen,
                    "unusable_qty": unusable,
                })
            snapshot_hash = snapshot_hash_v2(
                DEMO_SNAPSHOT_VERSION,
                "2026-12-28T12:00:00.000",
                items,
                DEMO_BATCHES,
                DEMO_RECEIPTS,
            )
            cur.execute(
                "INSERT INTO inventory_snapshots "
                "(snapshot_version, as_of, snapshot_hash, snapshot_schema, source_system, source_ref, created_at) "
                "VALUES (%s, %s, %s, 2, 'wms_sandbox', %s, %s)",
                (
                    DEMO_SNAPSHOT_VERSION,
                    seed_supply.AS_OF_DB,
                    snapshot_hash,
                    "demo:wms_sandbox:TNT-000001:ENV-000001",
                    seed_supply.FIXED_AT,
                ),
            )
            cur.executemany(
                "INSERT INTO inventory_items "
                "(snapshot_version, sku_id, on_hand_qty, in_transit_qty, reserved_qty, frozen_qty, unusable_qty) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        DEMO_SNAPSHOT_VERSION, i["sku_id"], i["on_hand_qty"], i["in_transit_qty"],
                        i["reserved_qty"], i["frozen_qty"], i["unusable_qty"],
                    )
                    for i in items
                ],
            )
            cur.executemany(
                "INSERT INTO inventory_inbound_batches "
                "(snapshot_version, batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'IN_TRANSIT')",
                [
                    (
                        DEMO_SNAPSHOT_VERSION, b["batch_id"], b["sku_id"], b["warehouse_id"],
                        b["qty"], b["eta_date"], b["transport_mode"], b["source_ref"],
                    )
                    for b in DEMO_BATCHES
                ],
            )
            cur.executemany(
                "INSERT INTO inventory_receipt_facts "
                "(snapshot_version, receipt_id, sku_id, warehouse_id, purchase_order_ref, "
                " expected_qty, received_qty, qualified_qty, inspection_status, source_ref, source_updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        DEMO_SNAPSHOT_VERSION, r["receipt_id"], r["sku_id"], r["warehouse_id"],
                        r["purchase_order_ref"], r["expected_qty"], r["received_qty"],
                        r["qualified_qty"], r["inspection_status"], r["source_ref"],
                        r["source_updated_at"],
                    )
                    for r in DEMO_RECEIPTS
                ],
            )
        conn.commit()
        return {
            "snapshot_version": DEMO_SNAPSHOT_VERSION,
            "batches": len(DEMO_BATCHES),
            "receipts": len(DEMO_RECEIPTS),
            "hash": snapshot_hash,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def restore_demo(dev_db: str) -> int:
    conn = _connect(dev_db)
    try:
        with conn.cursor() as cur:
            _delete_demo_snapshot(cur)
            cur.execute("SELECT COUNT(*) FROM inventory_snapshots WHERE snapshot_version=1")
            canonical = int(cur.fetchone()[0])
            if canonical != 1:
                raise RuntimeError(f"{dev_db}: canonical snapshot v1 missing after restore")
        conn.commit()
        return canonical
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed/reset dev-only v4 warehouse-read demo snapshot (schema 2)")
    parser.add_argument("--restore", action="store_true", help="delete demo snapshot v2 and restore canonical snapshot v1")
    args = parser.parse_args()
    topology = _env.schema_topology()
    dev_db = topology["supply"]["name"]
    if args.restore:
        restore_demo(dev_db)
        print(f"RESTORE DEMO IN-TRANSIT OK ({dev_db}): canonical snapshot v1 restored, demo snapshot v2 removed")
        return 0
    info = seed_demo(dev_db)
    print(
        f"SEED DEMO IN-TRANSIT OK ({dev_db}): snapshot={info['snapshot_version']} schema=2 "
        f"batches={info['batches']} receipts={info['receipts']} hash={info['hash'][:12]}…"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())