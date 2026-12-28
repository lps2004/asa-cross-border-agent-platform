# -*- coding: utf-8 -*-
"""Seed deterministic M0 supply fixtures into asa_supply / asa_supply_test.

Fixed data:
- 2 warehouses, 4 suppliers, 16 SKUs, policy SP-2026-12-v1 (budget 300000 cents)
- inventory snapshot v1 with recomputable snapshot_hash
- 28-day sales history (448 rows), 6 future promo-calendar rows
- Expected rule classification distribution: 4/4/3/3/2 (verified by tests)

Idempotent: presence of meta.supply_seed_version = v0.3-m0 with matching counts
skips reseeding; a partially seeded schema without the marker is rejected.
Run: python scripts/seed_supply.py [--env all|dev|test]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timedelta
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
AS_OF_DB = "2026-12-28 12:00:00.000"
FIXED_AT = "2026-12-28 00:00:00.000"
FIXTURES_VERSION = "v0.3-m0"
MARKER_KEY = "supply_seed_version"
D0 = date(2026, 12, 28)
SALES_DAYS = 28

UNIT_COST_CENTS = {
    "SKU-1001": 1200, "SKU-1002": 1300, "SKU-1003": 1400, "SKU-1004": 1500,
    "SKU-1005": 1100, "SKU-1006": 1200, "SKU-1007": 1300, "SKU-1008": 1400,
    "SKU-1009": 1500, "SKU-1010": 1600, "SKU-1011": 1700,
    "SKU-1012": 1800, "SKU-1013": 1900, "SKU-1014": 2000,
    "SKU-1015": 2100, "SKU-1016": 2200,
}
# (on_hand_qty, in_transit_qty, reserved_qty)
INVENTORY_BY_SKU = {
    "SKU-1001": (12, 0, 0), "SKU-1002": (12, 0, 0), "SKU-1003": (12, 0, 0), "SKU-1004": (12, 0, 0),
    "SKU-1005": (40, 0, 2), "SKU-1006": (40, 0, 2), "SKU-1007": (40, 0, 2), "SKU-1008": (40, 0, 2),
    "SKU-1009": (35, 0, 5), "SKU-1010": (35, 0, 5), "SKU-1011": (35, 0, 5),
    "SKU-1012": (50, 0, 0), "SKU-1013": (50, 0, 0), "SKU-1014": (50, 0, 0),
    "SKU-1015": (20, 0, 0), "SKU-1016": (20, 0, 0),
}
DAILY_QTY_BY_SKU = {
    **{f"SKU-{n}": 2 for n in range(1001, 1015)},
    "SKU-1015": 0, "SKU-1016": 0,
}

SUPPLY_POLICY = {
    "version": F.SUPPLY_POLICY_ID,
    "horizon_days": 14,
    "lookback_days": 28,
    "week_weights": [0.5, 0.3, 0.2],
    "promo_uplift_bps": 2500,
    "safety_days": 5,
    "sea_days": 30,
    "air_days": 7,
    "stockout_risk_days": 7,
    "slow_moving_days": 60,
    "plan_budget_cents": F.SUPPLY_BUDGET_CENTS,
    "approval_ttl_minutes": 1440,
    "apply_window_minutes": 15,
}

WAREHOUSE_ROWS = [
    ("WH-US-01", "美国合成仓", "US"),
    ("WH-DE-01", "德国合成仓", "DE"),
]
SUPPLIER_ROWS = [
    ("SUP-01", "合成供应商一", "US", "USD"),
    ("SUP-02", "合成供应商二", "DE", "USD"),
    ("SUP-03", "合成供应商三", "CN", "USD"),
    ("SUP-04", "合成供应商四", "JP", "USD"),
]


def _connect(database: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
        database=database, charset="utf8mb4", autocommit=False,
    )


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_snapshot_hash(snapshot_version: int, as_of: str, items: list[tuple[str, int, int, int]]) -> str:
    payload = {
        "snapshot_version": snapshot_version,
        "as_of": as_of,
        "items": [
            {"sku_id": sku, "on_hand_qty": on, "in_transit_qty": transit, "reserved_qty": reserved}
            for sku, on, transit, reserved in sorted(items)
        ],
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def build_rows() -> dict[str, list]:
    skus = []
    for idx, sku in enumerate(F.SKU_IDS):
        skus.append((
            sku,
            f"合成商品 {sku}",
            F.CATEGORIES[idx % len(F.CATEGORIES)],
            F.WAREHOUSES[idx % len(F.WAREHOUSES)],
            F.SUPPLIERS[idx % len(F.SUPPLIERS)],
            UNIT_COST_CENTS[sku],
            10,
            10,
            1,
        ))
    snapshot_items = [
        (sku, INVENTORY_BY_SKU[sku][0], INVENTORY_BY_SKU[sku][1], INVENTORY_BY_SKU[sku][2])
        for sku in F.SKU_IDS
    ]
    snapshot_hash = compute_snapshot_hash(1, AS_OF_TEXT, snapshot_items)
    sales = []
    for sku in F.SKU_IDS:
        for offset in range(SALES_DAYS):
            sale_date = D0 - timedelta(days=SALES_DAYS - offset)  # 2026-11-30 .. 2026-12-27
            sales.append((sku, sale_date.isoformat(), DAILY_QTY_BY_SKU[sku], 0))
    promos = [(name, sku, promo_date) for name, sku, start, _end, _pct in F.PROMO_EVENTS
              for promo_date in [start]]
    assert len(promos) == 6 and len({(sku, d) for _n, sku, d in promos}) == 6
    for _name, _sku, promo_date in promos:
        assert D0.isoformat() <= promo_date <= (D0 + timedelta(days=13)).isoformat()

    return {
        "warehouses": WAREHOUSE_ROWS,
        "suppliers": SUPPLIER_ROWS,
        "skus": skus,
        "supply_policies": [(F.SUPPLY_POLICY_ID, json.dumps(SUPPLY_POLICY, ensure_ascii=False, separators=(",", ":")),
                             1, FIXED_AT)],
        "inventory_snapshots": [(1, AS_OF_DB, snapshot_hash, FIXED_AT)],
        "inventory_items": [(1, sku, on, transit, reserved) for sku, on, transit, reserved in snapshot_items],
        "sales_history": sales,
        "promo_calendar": promos,
        "meta": [
            ("seed", SEED),
            ("as_of_frozen", AS_OF_TEXT),
            ("fixtures_version", FIXTURES_VERSION),
            (MARKER_KEY, FIXTURES_VERSION),
        ],
    }


def _counts(cur, db: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in ("warehouses", "suppliers", "skus", "supply_policies", "inventory_snapshots",
                  "inventory_items", "sales_history", "promo_calendar"):
        cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
        counts[table] = cur.fetchone()[0]
    return counts


EXPECTED_COUNTS = {
    "warehouses": 2,
    "suppliers": 4,
    "skus": 16,
    "supply_policies": 1,
    "inventory_snapshots": 1,
    "inventory_items": 16,
    "sales_history": 448,
    "promo_calendar": 6,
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
                "INSERT INTO warehouses (warehouse_id, name, country) VALUES (%s, %s, %s)",
                rows["warehouses"],
            )
            cur.executemany(
                "INSERT INTO suppliers (supplier_id, name, country, currency) VALUES (%s, %s, %s, %s)",
                rows["suppliers"],
            )
            cur.executemany(
                "INSERT INTO skus (sku_id, title, category, warehouse_id, supplier_id, unit_cost_cents, "
                "moq, pack_size, active) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                rows["skus"],
            )
            cur.executemany(
                "INSERT INTO supply_policies (version, payload_json, active, created_at) VALUES (%s, %s, %s, %s)",
                rows["supply_policies"],
            )
            cur.executemany(
                "INSERT INTO inventory_snapshots (snapshot_version, as_of, snapshot_hash, created_at) "
                "VALUES (%s, %s, %s, %s)",
                rows["inventory_snapshots"],
            )
            cur.executemany(
                "INSERT INTO inventory_items (snapshot_version, sku_id, on_hand_qty, in_transit_qty, reserved_qty) "
                "VALUES (%s, %s, %s, %s, %s)",
                rows["inventory_items"],
            )
            cur.executemany(
                "INSERT INTO sales_history (sku_id, sale_date, qty, promo_flag) VALUES (%s, %s, %s, %s)",
                rows["sales_history"],
            )
            cur.executemany(
                "INSERT INTO promo_calendar (sku_id, promo_date, promo_name) VALUES (%s, %s, %s)",
                [(sku, promo_date, name) for name, sku, promo_date in rows["promo_calendar"]],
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
    parser = argparse.ArgumentParser(description="Seed deterministic supply fixtures")
    parser.add_argument("--env", choices=["all", "dev", "test"], default="all")
    args = parser.parse_args()
    topology = _env.schema_topology()
    envs = ["dev", "test"] if args.env == "all" else [args.env]
    for env_name in envs:
        slot = "name" if env_name == "dev" else "test_name"
        db = topology["supply"][slot]
        status, counts = seed_target(db)
        print(f"seed supply {env_name} ({db}): {status} counts={counts}")
    print("SEED SUPPLY OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())