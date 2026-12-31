# -*- coding: utf-8 -*-
"""ASA v0.3 database bootstrap.

Creates the 4 business schemas (+ 4 *_test schemas), 4 least-privilege accounts,
and applies migrations from migrations/{control,supply,trade,intel}.

Usage:
    python scripts/bootstrap_db.py            # idempotent: create missing + apply pending
    python scripts/bootstrap_db.py --env dev  # main schemas only
    python scripts/bootstrap_db.py --env test # test schemas only

This script never drops or truncates existing schemas/tables.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pymysql
from pymysql.constants import CLIENT

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import _env  # noqa: E402

IDENT_RE = re.compile(r"^[A-Za-z0-9_]+$")

# (schema_key, version, relative migration file)
MIGRATIONS: list[tuple[str, int, str]] = [
    ("control", 1, "migrations/control/0001_init.sql"),
    ("control", 2, "migrations/control/0002_v03_crm_ticket.sql"),
    ("control", 3, "migrations/control/0003_reliability.sql"),
    ("control", 4, "migrations/control/0004_replenishment_validity.sql"),
    ("supply", 1, "migrations/supply/0001_init.sql"),
    ("supply", 2, "migrations/supply/0002_inbound_batches.sql"),
    ("supply", 3, "migrations/supply/0003_warehouse_read_facts.sql"),
    ("trade", 1, "migrations/trade/0001_init.sql"),
    ("intel", 1, "migrations/intel/0001_init.sql"),
    ("intel", 2, "migrations/intel/0002_m5_governance.sql"),
    ("intel", 3, "migrations/intel/0003_auth.sql"),
]


def _safe_ident(value: str, label: str) -> str:
    if not IDENT_RE.match(value):
        raise ValueError(f"invalid {label}: {value!r}")
    return value


def root_connection(database: str | None = None):
    kw = _env.mysql_root_config()
    if database:
        kw["database"] = database
    return pymysql.connect(
        autocommit=True,
        client_flag=CLIENT.MULTI_STATEMENTS | CLIENT.FOUND_ROWS,
        **kw,
    )


def ensure_database(cur, db_name: str) -> None:
    db = _safe_ident(db_name, "database")
    cur.execute(
        f"CREATE DATABASE IF NOT EXISTS `{db}` "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
    )


def ensure_account(cur, user: str, password: str, databases: list[str]) -> None:
    account = _safe_ident(user, "user")
    dbs = [_safe_ident(db, "database") for db in databases]
    cur.execute(f"CREATE USER IF NOT EXISTS '{account}'@'%%' IDENTIFIED BY %s", (password,))
    # Keep grants exact (least privilege): replace any previous grants for this account.
    try:
        cur.execute(f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM '{account}'@'%'")
    except pymysql.err.OperationalError as exc:
        # 1141: no privileges currently granted; safe to continue.
        if exc.args and exc.args[0] != 1141:
            raise
    for db in dbs:
        cur.execute(f"GRANT ALL PRIVILEGES ON `{db}`.* TO '{account}'@'%'")
    cur.execute("FLUSH PRIVILEGES")


def _migration_marker(schema_key: str, version: int, rel_path: str) -> str:
    return f"migration:{schema_key}:{version:04d}:{Path(rel_path).stem}"


def _is_applied(cur, schema_key: str, version: int, rel_path: str, target_db: str, control_db: str) -> bool:
    if schema_key == "intel":
        # asa_intel intentionally has 40 business tables (39 base + import_jobs) and no schema_migrations/meta;
        # track its migration marker in the paired asa_control.meta table.
        cur.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema=%s AND table_name='meta'",
            (control_db,),
        )
        if cur.fetchone() is None:
            return False
        cur.execute(
            f"SELECT meta_value FROM `{control_db}`.meta WHERE meta_key=%s",
            (_migration_marker(schema_key, version, rel_path),),
        )
        return cur.fetchone() is not None

    cur.execute(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema=%s AND table_name='schema_migrations'",
        (target_db,),
    )
    if cur.fetchone() is None:
        return False
    cur.execute(
        f"SELECT 1 FROM `{target_db}`.schema_migrations WHERE version=%s",
        (version,),
    )
    return cur.fetchone() is not None


def _record_applied(cur, schema_key: str, version: int, rel_path: str, target_db: str, control_db: str) -> None:
    if schema_key == "intel":
        marker = _migration_marker(schema_key, version, rel_path)
        cur.execute("SELECT NOW(3)")
        applied_at = cur.fetchone()[0].isoformat(timespec="milliseconds")
        cur.execute(
            f"INSERT INTO `{control_db}`.meta (meta_key, meta_value) "
            "VALUES (%s, %s) ON DUPLICATE KEY UPDATE meta_value=VALUES(meta_value)",
            (marker, f"applied_at={applied_at}"),
        )
        return
    cur.execute(
        f"INSERT INTO `{target_db}`.schema_migrations (version, name, applied_at) "
        "VALUES (%s, %s, NOW(3))",
        (version, Path(rel_path).name),
    )


def apply_migration(root_cur, topology: dict, schema_key: str, version: int, rel_path: str, select: str) -> str:
    target_key = "name" if select == "dev" else "test_name"
    target_db = _safe_ident(topology[schema_key][target_key], "database")
    control_db = _safe_ident(topology["control"][target_key], "database")

    if _is_applied(root_cur, schema_key, version, rel_path, target_db, control_db):
        return f"skip {schema_key}/{Path(rel_path).name} -> {target_db} (already applied)"

    sql_path = ROOT / rel_path
    sql = sql_path.read_text(encoding="utf-8")
    conn = root_connection(target_db)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            while cur.nextset():
                pass
    finally:
        conn.close()

    _record_applied(root_cur, schema_key, version, rel_path, target_db, control_db)
    return f"apply {schema_key}/{Path(rel_path).name} -> {target_db}"


def bootstrap(select: str = "all") -> list[str]:
    topology = _env.schema_topology()
    log: list[str] = []
    conn = root_connection()
    try:
        with conn.cursor() as cur:
            # 1) schemas
            for key, cfg in topology.items():
                dbs = [cfg["name"], cfg["test_name"]] if select == "all" else [
                    cfg["name"] if select == "dev" else cfg["test_name"]
                ]
                for db in dbs:
                    ensure_database(cur, db)
                    log.append(f"schema {db} ready")

            # 2) accounts (always grant main + test pair; both exist after full bootstrap)
            for key, cfg in topology.items():
                ensure_account(cur, cfg["user"], cfg["password"], [cfg["name"], cfg["test_name"]])
                log.append(f"account {cfg['user']} -> {cfg['name']}, {cfg['test_name']}")

            # 3) migrations, control first so meta exists for intel markers
            envs = ["dev", "test"] if select == "all" else [select]
            for env_name in envs:
                for schema_key, version, rel_path in MIGRATIONS:
                    log.append(apply_migration(cur, topology, schema_key, version, rel_path, env_name))
    finally:
        conn.close()
    return log


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap ASA v0.3 MySQL schemas/migrations")
    parser.add_argument("--env", choices=["all", "dev", "test"], default="all")
    args = parser.parse_args()
    try:
        lines = bootstrap(args.env)
    except Exception as exc:  # noqa: BLE001 - CLI must surface the real failure
        print(f"BOOTSTRAP FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    print(f"BOOTSTRAP OK ({args.env}): {len(lines)} actions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())