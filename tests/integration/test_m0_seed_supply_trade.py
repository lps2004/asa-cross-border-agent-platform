# -*- coding: utf-8 -*-
"""M0-T3 synthetic seed tests for supply and trade schemas (dev + test pairs)."""
from __future__ import annotations

from datetime import date
from fractions import Fraction
from pathlib import Path
import sys

import pymysql
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.fixtures import synthetic as F  # noqa: E402
from scripts import _env, seed_supply, seed_trade  # noqa: E402


def _connect(db: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
        database=db, charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
    )


def _db_names() -> dict[str, dict[str, str]]:
    return _env.schema_topology()


def _round_half_up(value: Fraction, ndigits: int = 2) -> Fraction:
    scale = 10 ** ndigits
    scaled = value * scale
    num = (2 * scaled.numerator + scaled.denominator) // (2 * scaled.denominator)
    return Fraction(num, scale)


def _ceil_frac(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def test_supply_seed_counts_and_idempotent():
    topo = _db_names()
    for env_name, slot in (("dev", "name"), ("test", "test_name")):
        db = topo["supply"][slot]
        conn = _connect(db)
        try:
            with conn.cursor() as cur:
                for table, expected in seed_supply.EXPECTED_COUNTS.items():
                    cur.execute(f"SELECT COUNT(*) AS c FROM `{table}`")
                    assert cur.fetchone()["c"] == expected, (env_name, table)
                cur.execute("SELECT meta_value FROM meta WHERE meta_key=%s", (seed_supply.MARKER_KEY,))
                assert cur.fetchone()["meta_value"] == "v0.3-m0"
        finally:
            conn.close()
        status, counts = seed_supply.seed_target(db)
        assert status == "skipped", env_name
        assert counts == seed_supply.EXPECTED_COUNTS


def test_supply_snapshot_hash_and_policy_payload():
    topo = _db_names()
    conn = _connect(topo["supply"]["name"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot_version, as_of, snapshot_hash FROM inventory_snapshots")
            snap = cur.fetchone()
            assert snap["snapshot_version"] == 1
            assert str(snap["as_of"]).startswith("2026-12-28 12:00:00")
            cur.execute("SELECT sku_id, on_hand_qty, in_transit_qty, reserved_qty FROM inventory_items ORDER BY sku_id")
            items = [(r["sku_id"], r["on_hand_qty"], r["in_transit_qty"], r["reserved_qty"]) for r in cur.fetchall()]
            assert len(items) == 16
            recomputed = seed_supply.compute_snapshot_hash(1, seed_supply.AS_OF_TEXT, items)
            assert snap["snapshot_hash"] == recomputed
            cur.execute("SELECT version, payload_json, active FROM supply_policies")
            pol = cur.fetchone()
            assert pol["version"] == "SP-2026-12-v1" and pol["active"] == 1
            payload = pol["payload_json"]
            if isinstance(payload, str):
                import json
                payload = json.loads(payload)
            assert payload["plan_budget_cents"] == 300000
            assert payload["week_weights"] == [0.5, 0.3, 0.2]
            assert payload["promo_uplift_bps"] == 2500
            assert payload["horizon_days"] == 14 and payload["lookback_days"] == 28
    finally:
        conn.close()


def test_promo_calendar_six_future_rows():
    topo = _db_names()
    conn = _connect(topo["supply"]["name"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT sku_id, promo_date, promo_name FROM promo_calendar ORDER BY promo_name")
            rows = cur.fetchall()
            assert len(rows) == 6
            assert len({r["sku_id"] for r in rows}) == 6
            assert len({r["promo_name"] for r in rows}) == 6
            for row in rows:
                assert date(2026, 12, 28) <= row["promo_date"] <= date(2027, 1, 10)
    finally:
        conn.close()


def test_supply_rule_baseline_classification_distribution_4_4_3_3_2():
    topo = _db_names()
    conn = _connect(topo["supply"]["name"])
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT s.sku_id, s.warehouse_id, s.supplier_id, s.unit_cost_cents, s.moq, s.pack_size, "
                "i.on_hand_qty, i.in_transit_qty, i.reserved_qty "
                "FROM skus s JOIN inventory_items i ON i.sku_id=s.sku_id AND i.snapshot_version=1 "
                "ORDER BY s.sku_id"
            )
            skus = {r["sku_id"]: r for r in cur.fetchall()}
            assert len(skus) == 16
            cur.execute("SELECT sku_id, sale_date, qty, promo_flag FROM sales_history ORDER BY sku_id, sale_date")
            sales: dict[str, dict[date, int]] = {}
            for r in cur.fetchall():
                sales.setdefault(r["sku_id"], {})[r["sale_date"]] = r["qty"]
            assert sum(len(v) for v in sales.values()) == 448
            cur.execute("SELECT sku_id, promo_date FROM promo_calendar")
            promo_days: dict[str, int] = {}
            for r in cur.fetchall():
                promo_days[r["sku_id"]] = promo_days.get(r["sku_id"], 0) + 1
    finally:
        conn.close()

    policy = seed_supply.SUPPLY_POLICY
    d0 = date(2026, 12, 28)
    expected = dict(F.CLASSIFICATION_BY_SKU)
    got: dict[str, str] = {}
    total_cost = 0
    suggested_count = 0
    for sku, row in skus.items():
        by_day = sales[sku]
        # All 28 historical days must exist; missing day is DATA_INCOMPLETE (not 0).
        for offset in range(28, 0, -1):
            assert date.fromordinal(d0.toordinal() - offset) in by_day, sku
        d1 = Fraction(sum(by_day[date.fromordinal(d0.toordinal() - k)] for k in range(1, 8)), 7)
        d2 = Fraction(sum(by_day[date.fromordinal(d0.toordinal() - k)] for k in range(8, 15)), 7)
        d3 = Fraction(sum(by_day[date.fromordinal(d0.toordinal() - k)] for k in range(15, 29)), 14)
        base_daily = _round_half_up(Fraction(1, 2) * d1 + Fraction(3, 10) * d2 + Fraction(1, 5) * d3, 2)
        forecast = _ceil_frac(base_daily * policy["horizon_days"]
                              + Fraction(promo_days.get(sku, 0) * base_daily * policy["promo_uplift_bps"], 10000))
        safety = _ceil_frac(base_daily * policy["safety_days"])
        target = forecast + safety
        effective = max(0, row["on_hand_qty"] - row["reserved_qty"]) + row["in_transit_qty"]
        gap = target - effective
        if base_daily == 0:
            coverage = None
        else:
            coverage = _round_half_up(Fraction(effective) / base_daily, 1)
        if base_daily == 0 or (coverage is not None and coverage > policy["slow_moving_days"]):
            cls = "SLOW_MOVING"
        elif coverage < policy["stockout_risk_days"]:
            cls = "STOCKOUT_RISK"
        elif promo_days.get(sku, 0) > 0 and gap > 0:
            cls = "PROMO_STOCK"
        elif gap <= 0:
            cls = "HEALTHY"
        else:
            cls = "REGULAR"
        got[sku] = cls
        assert cls == expected[sku], (sku, cls, expected[sku], base_daily, coverage, gap, promo_days.get(sku, 0))
        if cls in ("STOCKOUT_RISK", "PROMO_STOCK", "REGULAR") and gap > 0:
            pack = row["pack_size"]
            rounded_gap = _ceil_frac(Fraction(gap, pack)) * pack
            moq_qty = _ceil_frac(Fraction(row["moq"], pack)) * pack
            suggested = max(rounded_gap, moq_qty)
            total_cost += suggested * row["unit_cost_cents"]
            suggested_count += 1
    assert sorted(got.values()).count("STOCKOUT_RISK") == 4
    assert sorted(got.values()).count("PROMO_STOCK") == 4
    assert sorted(got.values()).count("REGULAR") == 3
    assert sorted(got.values()).count("HEALTHY") == 3
    assert sorted(got.values()).count("SLOW_MOVING") == 2
    assert suggested_count == 11  # 4 stockout + 4 promo + 3 regular
    assert total_cost == 260000 and total_cost <= policy["plan_budget_cents"]


def test_trade_seed_counts_and_idempotent():
    topo = _db_names()
    for env_name, slot in (("dev", "name"), ("test", "test_name")):
        db = topo["trade"][slot]
        conn = _connect(db)
        try:
            with conn.cursor() as cur:
                for table, expected in seed_trade.EXPECTED_COUNTS.items():
                    cur.execute(f"SELECT COUNT(*) AS c FROM `{table}`")
                    assert cur.fetchone()["c"] == expected, (env_name, table)
                cur.execute("SELECT meta_value FROM meta WHERE meta_key=%s", (seed_trade.MARKER_KEY,))
                assert cur.fetchone()["meta_value"] == "v0.3-m0"
        finally:
            conn.close()
        status, counts = seed_trade.seed_target(db)
        assert status == "skipped", env_name
        assert counts == seed_trade.EXPECTED_COUNTS


def test_trade_fixture_invariants_and_status_timestamps():
    topo = _db_names()
    conn = _connect(topo["trade"]["name"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version, payload_json, active FROM policies")
            pol = cur.fetchone()
            assert pol["version"] == "RP-2026-12-v1" and pol["active"] == 1
            payload = pol["payload_json"]
            if isinstance(payload, str):
                import json
                payload = json.loads(payload)
            assert payload["r1_threshold_cents"] == 10000 and payload["max_address_changes_per_order"] == 1
            assert len(payload["categories"]) == 6

            cur.execute("SELECT COUNT(DISTINCT customer_id) AS buyers, COUNT(DISTINCT status) AS st FROM orders")
            row = cur.fetchone()
            assert row["buyers"] == 8 and row["st"] == 4
            cur.execute("SELECT status, COUNT(*) AS c FROM orders GROUP BY status")
            status_counts = {r["status"]: r["c"] for r in cur.fetchall()}
            assert status_counts == {"PAID": 10, "SHIPPED": 16, "DELIVERED": 88, "CANCELLED": 6}
            cur.execute("SELECT COUNT(DISTINCT category) AS c FROM order_items")
            assert cur.fetchone()["c"] == 6
            cur.execute("SELECT COUNT(DISTINCT province) AS p, COUNT(DISTINCT CONCAT(province, '-', city)) AS c "
                        "FROM serviceable_regions")
            reg = cur.fetchone()
            assert reg["p"] == 7 and reg["c"] == 14

            cur.execute("SELECT o.id, o.order_no, o.status, o.goods_amount_cents, o.freight_cents, "
                        "o.discount_cents, o.paid_amount_cents, o.shipped_at, o.delivered_at, "
                        "o.address_id, a.customer_id AS addr_customer "
                        "FROM orders o JOIN addresses a ON a.id=o.address_id ORDER BY o.id")
            orders = cur.fetchall()
            assert len(orders) == 120
            for o in orders:
                assert o["paid_amount_cents"] == o["goods_amount_cents"] - o["discount_cents"] + o["freight_cents"]
                if o["status"] == "PAID":
                    assert o["shipped_at"] is None and o["delivered_at"] is None
                elif o["status"] == "SHIPPED":
                    assert o["shipped_at"] is not None and o["delivered_at"] is None
                elif o["status"] == "DELIVERED":
                    assert o["shipped_at"] is not None and o["delivered_at"] is not None
            cur.execute("SELECT o.customer_id AS order_customer, a.customer_id AS addr_customer "
                        "FROM orders o JOIN addresses a ON a.id=o.address_id")
            assert all(r["order_customer"] == r["addr_customer"] for r in cur.fetchall())

            cur.execute("SELECT order_id, SUM(discount_share_cents) AS ds, SUM(qty * unit_price_cents) AS goods "
                        "FROM order_items GROUP BY order_id")
            sums = cur.fetchall()
            assert len(sums) == 120
            by_id = {o["id"]: o for o in orders}
            for r in sums:
                assert r["ds"] == by_id[r["order_id"]]["discount_cents"]
                assert r["goods"] == by_id[r["order_id"]]["goods_amount_cents"]

            cur.execute("SELECT COUNT(*) AS c, SUM(remaining_cents = paid_amount_cents) AS ok FROM v_order_financials")
            v = cur.fetchone()
            assert v["c"] == 120 and v["ok"] == 120
    finally:
        conn.close()


def test_supply_and_trade_metadata_sync():
    topo = _db_names()
    for schema_slot in ("name", "test_name"):
        for key in ("supply", "trade"):
            db = topo[key][schema_slot]
            conn = _connect(db)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT meta_key, meta_value FROM meta WHERE meta_key IN ('seed','as_of_frozen','fixtures_version')")
                    meta = {r["meta_key"]: r["meta_value"] for r in cur.fetchall()}
                    assert meta["seed"] == "20261228"
                    assert meta["as_of_frozen"] == "2026-12-28T12:00:00+08:00"
                    assert meta["fixtures_version"] == "v0.3-m0"
            finally:
                conn.close()