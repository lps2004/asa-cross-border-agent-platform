# -*- coding: utf-8 -*-
"""Shared M4 test fixtures helpers.

Supply / Trade demo tables have append-only triggers, so the only clean way to
restore the seeded test state is TRUNCATE (bypasses DELETE triggers) followed by
re-seeding via the canonical seed scripts.  schema_migrations is preserved.
"""
from __future__ import annotations

from tests.conftest import connect_root

SUPPLY_TEST_TABLES = (
    "replenish_executions",
    "shipping_order_lines",
    "shipping_orders",
    "purchase_order_lines",
    "purchase_orders",
    "promo_calendar",
    "sales_history",
    "inventory_items",
    "inventory_receipt_facts",
    "inventory_inbound_batches",
    "inventory_snapshots",
    "supply_policies",
    "skus",
    "suppliers",
    "warehouses",
    "sequences",
    "audit_log",
    "meta",
)

TRADE_TEST_TABLES = (
    "executions",
    "address_changes",
    "refunds",
    "order_items",
    "orders",
    "addresses",
    "serviceable_regions",
    "policies",
    "sequences",
    "audit_log",
    "meta",
)

CONTROL_DELETE_ORDER = (
    "outbox_events",
    "idempotency_records",
    "executions",
    "attempts",
    "tasks",
    "gates",
    "changes",
    "handoff_tickets",
    "issued_ids",
    "quotes",
    "mutation_receipts",
    "messages",
    "delegations",
    "agent_runs",
    "runs",
    "sessions",
)


def clean_control_m4(control_db: str) -> None:
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            for table in CONTROL_DELETE_ORDER:
                cur.execute(f"DELETE FROM `{table}`")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()


def reset_supply_trade_test(topology: dict[str, dict[str, str]]) -> None:
    from scripts import seed_supply, seed_trade

    supply_db = topology["supply"]["test_name"]
    trade_db = topology["trade"]["test_name"]
    conn = connect_root()
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            for db, tables in ((supply_db, SUPPLY_TEST_TABLES), (trade_db, TRADE_TEST_TABLES)):
                for table in tables:
                    cur.execute(f"TRUNCATE TABLE `{db}`.`{table}`")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()
    seed_supply.seed_target(supply_db)
    seed_trade.seed_target(trade_db)