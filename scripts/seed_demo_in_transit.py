# -*- coding: utf-8 -*-
"""Seed/reset a dev-only v3 in-transit batch demo snapshot.

Creates inventory snapshot v2 (never mutates canonical snapshot v1) with:
- SKU-1001: 40 units ETA 2027-01-20  -> LATE (arrives 17 days after Jan 3 stockout)
- SKU-1005: 10 units ETA 2027-01-02  -> ON_TIME (arrives before stockout, order drops to 0)
- SKU-1003: 20 units ETA 2026-12-25  -> OVERDUE (excluded, warning only)
- SKU-1007: in_transit_qty=5, no batch rows -> UNBATCHED residual (excluded)

Run before manual demo / Playwright E2E:
    python scripts/seed_demo_workflow.py
    python scripts/seed_demo_in_transit.py

Restore canonical snapshot v1 afterwards:
    python scripts/seed_demo_in_transit.py --restore

This script writes only the local dev supply database (never *_test) and only
touches snapshot_version=2 and its batch rows.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pymysql

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
for p in (str(SCRIPTS_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _env  # noqa: E402
from scripts import seed_supply  # noqa: E402

DEMO_SNAPSHOT_VERSION = 2
DEMO_TRANSIT_OVERRIDES = {
    "SKU-1001": 40,
    "SKU-1005": 10,
    "SKU-1003": 20,
    "SKU-1007": 5,
}
DEMO_BATCHES = [
    (DEMO_SNAPSHOT_VERSION, "B-1001-LATE", "SKU-1001", "WH-US-01", 40, "2027-01-20", "sea", "ASN-DEMO-1001"),
    (DEMO_SNAPSHOT_VERSION, "B-1005-ON", "SKU-1005", "WH-US-01", 10, "2027-01-02", "air", "ASN-DEMO-1005"),
    (DEMO_SNAPSHOT_VERSION, "B-1003-OLD", "SKU-1003", "WH-US-01", 20, "2026-12-25", "sea", "ASN-DEMO-1003"),
]


def _connect(database: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
        database=database, charset="utf8mb4", autocommit=False,
    )


def _delete_demo_snapshot(cur) -> None:
    cur.execute("DELETE FROM inventory_inbound_batches WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))
    cur.execute("DELETE FROM inventory_items WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))
    cur.execute("DELETE FROM inventory_snapshots WHERE snapshot_version=%s", (DEMO_SNAPSHOT_VERSION,))


def seed_demo(dev_db: str) -> dict:
    conn = _connect(dev_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT sku_id, on_hand_qty, in_transit_qty, reserved_qty "
                "FROM inventory_items WHERE snapshot_version=1 ORDER BY sku_id"
            )
            rows = cur.fetchall()
            if len(rows) != len(seed_supply.INVENTORY_BY_SKU):
                raise RuntimeError(f"{dev_db}: canonical snapshot v1 missing/incomplete (rows={len(rows)})")
            _delete_demo_snapshot(cur)
            items = [
                (sku, int(on_hand), int(DEMO_TRANSIT_OVERRIDES.get(sku, in_transit)), int(reserved))
                for sku, on_hand, in_transit, reserved in rows
            ]
            snapshot_hash = seed_supply.compute_snapshot_hash(
                DEMO_SNAPSHOT_VERSION, seed_supply.AS_OF_TEXT, items,
            )
            cur.execute(
                "INSERT INTO inventory_snapshots (snapshot_version, as_of, snapshot_hash, created_at) "
                "VALUES (%s, %s, %s, %s)",
                (DEMO_SNAPSHOT_VERSION, seed_supply.AS_OF_DB, snapshot_hash, seed_supply.FIXED_AT),
            )
            cur.executemany(
                "INSERT INTO inventory_items (snapshot_version, sku_id, on_hand_qty, in_transit_qty, reserved_qty) "
                "VALUES (%s, %s, %s, %s, %s)",
                [(DEMO_SNAPSHOT_VERSION, sku, on, transit, reserved) for sku, on, transit, reserved in items],
            )
            cur.executemany(
                "INSERT INTO inventory_inbound_batches "
                "(snapshot_version, batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'IN_TRANSIT')",
                [(*row, ) for row in DEMO_BATCHES],
            )
        conn.commit()
        return {"snapshot_version": DEMO_SNAPSHOT_VERSION, "batches": len(DEMO_BATCHES), "hash": snapshot_hash}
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
    parser = argparse.ArgumentParser(description="Seed/reset dev-only v3 in-transit batch demo snapshot")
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
        f"SEED DEMO IN-TRANSIT OK ({dev_db}): snapshot={info['snapshot_version']} "
        f"batches={info['batches']} hash={info['hash'][:12]}…"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())