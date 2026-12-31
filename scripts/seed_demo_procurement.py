# -*- coding: utf-8 -*-
"""Seed/reset dev-only M20 procurement fulfillment demo data.

Creates four deterministic purchase orders in the local dev supply database:
- PO-2026-1201: received on time, clean receiving/QC (SKU-1005)
- PO-2026-1202: partial receipt + overdue + QC/qty discrepancy (SKU-1001)
- PO-2026-1203: ordered, overdue without receipt (SKU-1003)
- PO-2026-1204: received with QC exception qualified < received (SKU-1001)

Receiving/QC facts are appended to a new schema-2 snapshot copied from the
current latest snapshot (so existing warehouse read facts stay intact). Demo
purchase orders are inserted append-only; reruns reuse them. `--restore` removes
only demo snapshot rows and demo POs (if no other purchase orders exist).

Writes only the local dev supply database (never *_test).
Run:
    python scripts/seed_demo_procurement.py
    python scripts/seed_demo_procurement.py --restore
"""
from __future__ import annotations

import argparse
import hashlib
import json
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
from app.infrastructure.util import format_db_iso  # noqa: E402
from app.rules.snapshot_hashes import snapshot_hash_v2  # noqa: E402

MARKER_KEY = "demo_procurement_seed"
DEMO_SOURCE_REF = "demo:procurement:M20"
WAREHOUSE_ID = "WH-US-01"

DEMO_ORDERS = [
    {
        "po_no": "PO-2026-1201",
        "supplier_id": "SUP-01",
        "expected_arrival_date": date(2026, 12, 26),
        "created_at": datetime(2026, 12, 15, 10, 0, 0),
        "lines": [{"sku_id": "SKU-1005", "qty": 10}],
    },
    {
        "po_no": "PO-2026-1202",
        "supplier_id": "SUP-01",
        "expected_arrival_date": date(2026, 12, 27),
        "created_at": datetime(2026, 12, 16, 10, 0, 0),
        "lines": [{"sku_id": "SKU-1001", "qty": 20}],
    },
    {
        "po_no": "PO-2026-1203",
        "supplier_id": "SUP-03",
        "expected_arrival_date": date(2026, 12, 20),
        "created_at": datetime(2026, 12, 10, 10, 0, 0),
        "lines": [{"sku_id": "SKU-1003", "qty": 10}],
    },
    {
        "po_no": "PO-2026-1204",
        "supplier_id": "SUP-01",
        "expected_arrival_date": date(2026, 12, 30),
        "created_at": datetime(2026, 12, 18, 10, 0, 0),
        "lines": [{"sku_id": "SKU-1001", "qty": 10}],
    },
]
DEMO_RECEIPTS = [
    {
        "receipt_id": "RCV-1201", "sku_id": "SKU-1005", "warehouse_id": WAREHOUSE_ID,
        "purchase_order_ref": "PO-2026-1201", "expected_qty": 10, "received_qty": 10,
        "qualified_qty": 10, "inspection_status": "PASSED", "source_ref": "WMS-RCV-1201",
        "source_updated_at": datetime(2026, 12, 26, 9, 0, 0),
    },
    {
        "receipt_id": "RCV-1202", "sku_id": "SKU-1001", "warehouse_id": WAREHOUSE_ID,
        "purchase_order_ref": "PO-2026-1202", "expected_qty": 20, "received_qty": 8,
        "qualified_qty": 8, "inspection_status": "PARTIAL", "source_ref": "WMS-RCV-1202",
        "source_updated_at": datetime(2026, 12, 26, 10, 0, 0),
    },
    {
        "receipt_id": "RCV-1204", "sku_id": "SKU-1001", "warehouse_id": WAREHOUSE_ID,
        "purchase_order_ref": "PO-2026-1204", "expected_qty": 10, "received_qty": 10,
        "qualified_qty": 8, "inspection_status": "PASSED", "source_ref": "WMS-RCV-1204",
        "source_updated_at": datetime(2026, 12, 27, 11, 0, 0),
    },
]
RECEIPT_FIELDS = (
    "receipt_id", "sku_id", "warehouse_id", "purchase_order_ref", "expected_qty",
    "received_qty", "qualified_qty", "inspection_status", "source_ref", "source_updated_at",
)


def _connect(database: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
        database=database, charset="utf8mb4", autocommit=False,
    )


def _insert_demo_orders(cur) -> list[str]:
    inserted: list[str] = []
    for idx, order in enumerate(DEMO_ORDERS, start=1):
        cur.execute("SELECT id FROM purchase_orders WHERE po_no=%s", (order["po_no"],))
        if cur.fetchone() is not None:
            continue
        cost_by_sku: dict[str, int] = {}
        for line in order["lines"]:
            cur.execute(
                "SELECT supplier_id, warehouse_id, unit_cost_cents FROM skus WHERE sku_id=%s",
                (line["sku_id"],),
            )
            sku = cur.fetchone()
            if sku is None:
                raise RuntimeError(f"seed sku missing: {line['sku_id']}")
            if sku[0] != order["supplier_id"] or sku[1] != WAREHOUSE_ID:
                raise RuntimeError(
                    f"demo order {order['po_no']} supplier/warehouse mismatch for {line['sku_id']}"
                )
            cost_by_sku[line["sku_id"]] = int(sku[2])
        total = sum(int(line["qty"]) * cost_by_sku[line["sku_id"]] for line in order["lines"])
        idem = f"DEMO-M20-{idx:02d}"
        request_hash = hashlib.sha256(order["po_no"].encode("utf-8")).hexdigest()
        cur.execute(
            "INSERT INTO purchase_orders (po_no, idempotency_key, change_id, supplier_id, warehouse_id, "
            "currency, total_amount_cents, status, expected_arrival_date, request_hash, operator, via, created_at) "
            "VALUES (%s,%s,%s,%s,%s,'USD',%s,'DRAFT',%s,%s,'U-2001','replenish_agent',%s)",
            (
                order["po_no"], idem, idem, order["supplier_id"], WAREHOUSE_ID, total,
                order["expected_arrival_date"], request_hash, order["created_at"],
            ),
        )
        po_id = int(cur.lastrowid)
        for line_no, line in enumerate(order["lines"], start=1):
            unit_cost = cost_by_sku[line["sku_id"]]
            qty = int(line["qty"])
            cur.execute(
                "INSERT INTO purchase_order_lines (purchase_order_id, line_no, sku_id, qty, "
                "unit_cost_cents, line_amount_cents) VALUES (%s,%s,%s,%s,%s,%s)",
                (po_id, line_no, line["sku_id"], qty, unit_cost, qty * unit_cost),
            )
        inserted.append(order["po_no"])
    return inserted


def _read_base_snapshot(cur) -> dict:
    cur.execute(
        "SELECT snapshot_version, as_of, snapshot_hash, snapshot_schema, source_system, source_ref "
        "FROM inventory_snapshots ORDER BY snapshot_version DESC LIMIT 1"
    )
    snap = cur.fetchone()
    if snap is None:
        raise RuntimeError("canonical inventory snapshot is missing")
    version, as_of, _hash, schema, source_system, source_ref = snap
    schema = int(schema or 1)
    cur.execute(
        "SELECT sku_id, on_hand_qty, in_transit_qty, reserved_qty, frozen_qty, unusable_qty "
        "FROM inventory_items WHERE snapshot_version=%s ORDER BY sku_id",
        (version,),
    )
    items = [
        {
            "sku_id": r[0], "on_hand_qty": int(r[1]), "in_transit_qty": int(r[2]),
            "reserved_qty": int(r[3]), "frozen_qty": int(r[4]), "unusable_qty": int(r[5]),
        }
        for r in cur.fetchall()
    ]
    batches: list[dict] = []
    receipts: list[dict] = []
    if schema == 2:
        cur.execute(
            "SELECT batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status "
            "FROM inventory_inbound_batches WHERE snapshot_version=%s ORDER BY batch_id",
            (version,),
        )
        for r in cur.fetchall():
            batches.append({
                "batch_id": r[0], "sku_id": r[1], "warehouse_id": r[2], "qty": int(r[3]),
                "eta_date": r[4], "transport_mode": r[5], "source_ref": r[6], "status": r[7],
            })
        cur.execute(
            "SELECT receipt_id, sku_id, warehouse_id, purchase_order_ref, expected_qty, received_qty, "
            "qualified_qty, inspection_status, source_ref, source_updated_at "
            "FROM inventory_receipt_facts WHERE snapshot_version=%s ORDER BY receipt_id",
            (version,),
        )
        for r in cur.fetchall():
            receipts.append(dict(zip(RECEIPT_FIELDS, r)))
    return {
        "version": int(version),
        "as_of": as_of,
        "schema": schema,
        "source_system": source_system,
        "source_ref": source_ref,
        "items": items,
        "batches": batches,
        "receipts": receipts,
    }


def _create_demo_snapshot(cur) -> tuple[int, str]:
    base = _read_base_snapshot(cur)
    existing_ids = {r["receipt_id"] for r in base["receipts"]}
    if all(r["receipt_id"] in existing_ids for r in DEMO_RECEIPTS) and base["source_ref"] == DEMO_SOURCE_REF:
        return base["version"], "existing"
    cur.execute("SELECT COALESCE(MAX(snapshot_version), 0) + 1 AS v FROM inventory_snapshots")
    version = int(cur.fetchone()[0])
    receipts = [r for r in base["receipts"] if r["receipt_id"] not in {d["receipt_id"] for d in DEMO_RECEIPTS}]
    receipts.extend(dict(r) for r in DEMO_RECEIPTS)
    receipts.sort(key=lambda r: r["receipt_id"])
    batches = base["batches"]
    items = base["items"]
    as_of_iso = format_db_iso(base["as_of"])
    snapshot_hash = snapshot_hash_v2(version, as_of_iso, items, batches, receipts)
    cur.execute(
        "INSERT INTO inventory_snapshots (snapshot_version, as_of, snapshot_hash, snapshot_schema, "
        "source_system, source_ref, created_at) VALUES (%s,%s,%s,2,'wms_sandbox',%s,NOW(3))",
        (version, base["as_of"], snapshot_hash, DEMO_SOURCE_REF),
    )
    cur.executemany(
        "INSERT INTO inventory_items (snapshot_version, sku_id, on_hand_qty, in_transit_qty, "
        "reserved_qty, frozen_qty, unusable_qty) VALUES (%s,%s,%s,%s,%s,%s,%s)",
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
            "INSERT INTO inventory_inbound_batches (snapshot_version, batch_id, sku_id, warehouse_id, qty, "
            "eta_date, transport_mode, source_ref, status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [
                (
                    version, b["batch_id"], b["sku_id"], b["warehouse_id"], b["qty"],
                    b["eta_date"], b["transport_mode"], b["source_ref"], b["status"],
                )
                for b in batches
            ],
        )
    cur.executemany(
        "INSERT INTO inventory_receipt_facts (snapshot_version, receipt_id, sku_id, warehouse_id, "
        "purchase_order_ref, expected_qty, received_qty, qualified_qty, inspection_status, source_ref, "
        "source_updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        [
            (
                version, r["receipt_id"], r["sku_id"], r["warehouse_id"], r["purchase_order_ref"],
                r["expected_qty"], r["received_qty"], r["qualified_qty"], r["inspection_status"],
                r["source_ref"], r["source_updated_at"],
            )
            for r in receipts
        ],
    )
    return version, snapshot_hash


def seed_demo(dev_db: str) -> dict:
    conn = _connect(dev_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT meta_value FROM meta WHERE meta_key=%s", (MARKER_KEY,))
            marker_row = cur.fetchone()
            marker = json.loads(marker_row[0]) if marker_row else {}
            inserted = _insert_demo_orders(cur)
            version = marker.get("snapshot_version")
            snapshot_hash = None
            if version is not None:
                cur.execute(
                    "SELECT snapshot_hash FROM inventory_snapshots WHERE snapshot_version=%s AND source_ref=%s",
                    (version, DEMO_SOURCE_REF),
                )
                row = cur.fetchone()
                if row is not None:
                    snapshot_hash = row[0]
            if snapshot_hash is None:
                version, snapshot_hash = _create_demo_snapshot(cur)
            marker = {
                "snapshot_version": int(version),
                "po_nos": [o["po_no"] for o in DEMO_ORDERS],
                "receipt_ids": [r["receipt_id"] for r in DEMO_RECEIPTS],
            }
            cur.execute(
                "INSERT INTO meta (meta_key, meta_value) VALUES (%s,%s) "
                "ON DUPLICATE KEY UPDATE meta_value=VALUES(meta_value)",
                (MARKER_KEY, json.dumps(marker, ensure_ascii=False, sort_keys=True)),
            )
        conn.commit()
        return {
            "snapshot_version": int(version),
            "snapshot_hash": snapshot_hash,
            "inserted_orders": inserted,
            "orders": len(DEMO_ORDERS),
            "receipts": len(DEMO_RECEIPTS),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def restore_demo(dev_db: str) -> dict:
    conn = _connect(dev_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT meta_value FROM meta WHERE meta_key=%s", (MARKER_KEY,))
            row = cur.fetchone()
            marker = json.loads(row[0]) if row else {}
            removed_snapshot = None
            version = marker.get("snapshot_version")
            if version is not None:
                cur.execute(
                    "SELECT source_ref FROM inventory_snapshots WHERE snapshot_version=%s", (version,)
                )
                snap = cur.fetchone()
                if snap is not None and snap[0] == DEMO_SOURCE_REF:
                    cur.execute("DELETE FROM inventory_receipt_facts WHERE snapshot_version=%s", (version,))
                    cur.execute("DELETE FROM inventory_inbound_batches WHERE snapshot_version=%s", (version,))
                    cur.execute("DELETE FROM inventory_items WHERE snapshot_version=%s", (version,))
                    cur.execute("DELETE FROM inventory_snapshots WHERE snapshot_version=%s", (version,))
                    removed_snapshot = int(version)
            po_nos = marker.get("po_nos") or [o["po_no"] for o in DEMO_ORDERS]
            placeholders = ",".join(["%s"] * len(po_nos))
            cur.execute(
                f"SELECT COUNT(*) FROM purchase_orders WHERE po_no NOT IN ({placeholders})",
                tuple(po_nos),
            )
            other_orders = int(cur.fetchone()[0])
            removed_orders = 0
            if other_orders == 0:
                cur.execute("SELECT COUNT(*) FROM purchase_orders WHERE po_no IN (" + placeholders + ")", tuple(po_nos))
                demo_count = int(cur.fetchone()[0])
                if demo_count:
                    cur.execute("SET FOREIGN_KEY_CHECKS=0")
                    cur.execute("TRUNCATE TABLE purchase_order_lines")
                    cur.execute("TRUNCATE TABLE purchase_orders")
                    cur.execute("SET FOREIGN_KEY_CHECKS=1")
                    removed_orders = demo_count
            cur.execute("DELETE FROM meta WHERE meta_key=%s", (MARKER_KEY,))
        conn.commit()
        return {
            "removed_snapshot": removed_snapshot,
            "removed_orders": removed_orders,
            "kept_orders_due_to_other_data": bool(other_orders),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed/reset dev-only M20 procurement fulfillment demo data")
    parser.add_argument("--restore", action="store_true", help="remove demo snapshot and demo purchase orders")
    args = parser.parse_args()
    topology = _env.schema_topology()
    dev_db = topology["supply"]["name"]
    if args.restore:
        info = restore_demo(dev_db)
        print(
            f"RESTORE DEMO PROCUREMENT OK ({dev_db}): snapshot={info['removed_snapshot']} "
            f"orders={info['removed_orders']} kept_due_to_other_data={info['kept_orders_due_to_other_data']}"
        )
        return 0
    info = seed_demo(dev_db)
    print(
        f"SEED DEMO PROCUREMENT OK ({dev_db}): snapshot={info['snapshot_version']} "
        f"orders={info['orders']} receipts={info['receipts']} inserted={len(info['inserted_orders'])} "
        f"hash={str(info['snapshot_hash'])[:12]}…"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
