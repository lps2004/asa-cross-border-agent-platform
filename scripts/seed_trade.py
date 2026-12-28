# -*- coding: utf-8 -*-
"""Seed deterministic M0 trade/aftersales fixtures into asa_trade / asa_trade_test.

Fixed data:
- policy RP-2026-12-v1
- 7 provinces / 14 cities serviceable regions
- 8 buyers, 120 orders, 360 order lines, 6 categories
- Exact invariants: paid = goods - discount + freight and sum(discount_share) = discount
- 1 address per order (120 addresses), statuses: PAID=10, SHIPPED=16, DELIVERED=88, CANCELLED=6

Idempotent: meta.trade_seed_version = v0.3-m0 with matching counts skips reseeding;
a non-empty schema without the marker is rejected.
Run: python scripts/seed_trade.py [--env all|dev|test]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
for p in (str(SCRIPTS_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
import _env  # noqa: E402
from app.fixtures import synthetic as F  # noqa: E402

SEED = "20261228"
AS_OF_TEXT = "2026-12-28T12:00:00+08:00"
FIXED_AT = "2026-12-28 00:00:00.000"
FIXTURES_VERSION = "v0.3-m0"
MARKER_KEY = "trade_seed_version"
BASE_PAID_AT = datetime(2026, 11, 20, 9, 0, 0)

TRADE_POLICY = {
    "version": F.TRADE_POLICY_ID,
    "return_window_days": 15,
    "no_reason_window_days": 7,
    "final_sale_window_days": 7,
    "r1_threshold_cents": 10000,
    "approval_ttl_minutes": 1440,
    "apply_window_minutes": 15,
    "max_address_changes_per_order": 1,
    "reasons": ["no_reason", "quality", "damaged", "wrong_item"],
    "categories": list(F.CATEGORIES),
    "final_sale_categories": ["final_sale", "cross_border"],
    "merchant_fault_reasons": ["quality", "damaged", "wrong_item"],
    "risk_score_thresholds": [60, 85],
}


def _connect(database: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
        database=database, charset="utf8mb4", autocommit=False,
    )


def _fmt(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%d %H:%M:%S.000") if dt is not None else None


def build_rows() -> dict[str, list]:
    regions = []
    for province_code, cities in F.REGIONS:
        for city in cities:
            regions.append((province_code, city, "城区"))

    addresses = []
    orders = []
    items = []
    for order in F.ORDERS:
        order_id = int(order["order_no"].rsplit("-", 1)[1])
        buyer = order["user_id"]
        addresses.append((
            order_id, buyer, f"买家{buyer[-2:]}", f"1380000{order_id:04d}",
            order["province_code"], order["city"], "城区", f"合成地址 {order['order_no']}",
            FIXED_AT,
        ))
        paid_at = BASE_PAID_AT + timedelta(hours=order_id)
        shipped_at = None
        delivered_at = None
        if order["status"] in ("SHIPPED", "DELIVERED"):
            shipped_at = paid_at + timedelta(days=1)
        if order["status"] == "DELIVERED":
            delivered_at = paid_at + timedelta(days=3)
        orders.append((
            order_id, order["order_no"], buyer, order["status"],
            order["goods_cents"], order["freight_cents"], order["discount_cents"], order["paid_cents"],
            _fmt(paid_at), _fmt(shipped_at), _fmt(delivered_at), order_id, 0, 1,
            _fmt(paid_at), _fmt(paid_at),
        ))
        for item in order["items"]:
            category = item["category"]
            items.append((
                order_id, item["line_no"], item["sku_id"],
                f"合成商品 {category} {item['sku_id']}", category,
                item["qty"], item["unit_price_cents"], item["discount_share_cents"],
                0, int(bool(item["opened"])),
                int(category == "final_sale"), int(category == "cross_border"),
                _fmt(delivered_at),
            ))

    return {
        "serviceable_regions": regions,
        "addresses": addresses,
        "orders": orders,
        "order_items": items,
        "policies": [(
            F.TRADE_POLICY_ID,
            json.dumps(TRADE_POLICY, ensure_ascii=False, separators=(",", ":")),
            1, FIXED_AT,
        )],
        "meta": [
            ("seed", SEED),
            ("as_of_frozen", AS_OF_TEXT),
            ("fixtures_version", FIXTURES_VERSION),
            (MARKER_KEY, FIXTURES_VERSION),
        ],
    }


def _counts(cur, db: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in ("policies", "serviceable_regions", "addresses", "orders", "order_items",
                  "refunds", "address_changes", "executions"):
        cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
        counts[table] = cur.fetchone()[0]
    return counts


EXPECTED_COUNTS = {
    "policies": 1,
    "serviceable_regions": 14,
    "addresses": 120,
    "orders": 120,
    "order_items": 360,
    "refunds": 0,
    "address_changes": 0,
    "executions": 0,
}


def seed_target(db: str) -> tuple[str, dict[str, int]]:
    rows = build_rows()
    conn = _connect(db)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT meta_value FROM `{db}`.meta WHERE meta_key=%s", (MARKER_KEY,))
            marker = cur.fetchone()
            counts = _counts(cur, db)
            if marker and marker[0] == FIXTURES_VERSION:
                if counts != EXPECTED_COUNTS:
                    raise RuntimeError(f"{db}: seed marker present but counts mismatch: {counts}")
                conn.commit()
                return "skipped", counts
            if any(counts.values()):
                raise RuntimeError(f"{db}: seed tables not empty and marker absent: {counts}; reset DB first")
            cur.executemany(
                "INSERT INTO serviceable_regions (province, city, district) VALUES (%s, %s, %s)",
                rows["serviceable_regions"],
            )
            cur.executemany(
                "INSERT INTO addresses (id, customer_id, recipient, phone, province, city, district, detail, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                rows["addresses"],
            )
            cur.executemany(
                "INSERT INTO orders (id, order_no, customer_id, status, goods_amount_cents, freight_cents, "
                "discount_cents, paid_amount_cents, paid_at, shipped_at, delivered_at, address_id, "
                "address_changed_count, snapshot_version, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                rows["orders"],
            )
            cur.executemany(
                "INSERT INTO order_items (order_id, line_no, sku, title, category, qty, unit_price_cents, "
                "discount_share_cents, returned_qty, opened, final_sale, cross_border, delivered_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                rows["order_items"],
            )
            cur.executemany(
                "INSERT INTO policies (version, payload_json, active, created_at) VALUES (%s, %s, %s, %s)",
                rows["policies"],
            )
            cur.executemany(
                "INSERT INTO meta (meta_key, meta_value) VALUES (%s, %s) "
                "ON DUPLICATE KEY UPDATE meta_value=VALUES(meta_value)",
                rows["meta"],
            )
            counts = _counts(cur, db)
        conn.commit()
        return "seeded", counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed deterministic trade fixtures")
    parser.add_argument("--env", choices=["all", "dev", "test"], default="all")
    args = parser.parse_args()
    topology = _env.schema_topology()
    envs = ["dev", "test"] if args.env == "all" else [args.env]
    for env_name in envs:
        slot = "name" if env_name == "dev" else "test_name"
        db = topology["trade"][slot]
        status, counts = seed_target(db)
        print(f"seed trade {env_name} ({db}): {status} counts={counts}")
    print("SEED TRADE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())