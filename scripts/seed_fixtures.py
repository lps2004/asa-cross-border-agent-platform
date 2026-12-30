# -*- coding: utf-8 -*-
"""Seed deterministic M0 fixtures: two tenants, four environments, 19 users and 9 platform roles.

Usage:
    python scripts/seed_fixtures.py              # dev and test schemas
    python scripts/seed_fixtures.py --env test   # asa_intel_test only

Idempotent via deterministic IDs + ON DUPLICATE KEY UPDATE. Synthetic data only.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pymysql

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import _env  # noqa: E402

FIXED_AT = "2026-12-28 00:00:00.000"
SEED = "20261228"
AS_OF = "2026-12-28T12:00:00+08:00"

TENANTS = [
    ("TNT-000001", "租户一（合成演示）", "ACTIVE", FIXED_AT),
    ("TNT-000002", "租户二（合成演示）", "ACTIVE", FIXED_AT),
]

ENVIRONMENTS = [
    ("ENV-000001", "TNT-000001", "prod", "生产（合成）", FIXED_AT),
    ("ENV-000002", "TNT-000001", "sandbox", "沙箱（合成）", FIXED_AT),
    ("ENV-000003", "TNT-000002", "prod", "生产（合成）", FIXED_AT),
    ("ENV-000004", "TNT-000002", "sandbox", "沙箱（合成）", FIXED_AT),
]

# (user_id, tenant_id, display_name, role_code, shop_id, warehouse_id, customer_id)
USER_GRANTS = [
    # Tenant 1: all 9 platform roles, including fixed demo operators/approvers.
    ("U-1001", "TNT-000001", "租户一管理员", "ADMIN", None, None, None),
    ("U-1002", "TNT-000001", "租户一集成员", "INTEGRATOR", None, None, None),
    ("U-1003", "TNT-000001", "租户一分析员", "ANALYST", "SHOP-US-01", None, None),
    ("U-1004", "TNT-000001", "租户一财务", "FINANCE", None, None, None),
    ("U-1005", "TNT-000001", "租户一执行员", "EXECUTOR", None, None, None),
    ("U-1006", "TNT-000001", "租户一审阅员", "AUDITOR", None, None, None),
    ("U-2001", "TNT-000001", "演示操作员一（补货）", "BUYER", None, "WH-US-01", None),
    ("U-2002", "TNT-000001", "演示操作员二（客服）", "SUPPORT", None, None, "CUST-001"),
    ("A-01", "TNT-000001", "演示审批人一", "MANAGER", None, None, None),
    ("A-02", "TNT-000001", "演示审批人二", "MANAGER", None, None, None),
    # Tenant 2: isolated copy of all 9 roles with DE-scoped analyst/buyer.
    ("U-3001", "TNT-000002", "租户二管理员", "ADMIN", None, None, None),
    ("U-3002", "TNT-000002", "租户二集成员", "INTEGRATOR", None, None, None),
    ("U-3003", "TNT-000002", "租户二分析员", "ANALYST", "SHOP-DE-01", None, None),
    ("U-3004", "TNT-000002", "租户二采购买手", "BUYER", None, "WH-DE-01", None),
    ("U-3005", "TNT-000002", "租户二客服", "SUPPORT", None, None, None),
    ("U-3006", "TNT-000002", "租户二财务", "FINANCE", None, None, None),
    ("U-3007", "TNT-000002", "租户二审批人", "MANAGER", None, None, None),
    ("U-3008", "TNT-000002", "租户二执行员", "EXECUTOR", None, None, None),
    ("U-3009", "TNT-000002", "租户二审阅员", "AUDITOR", None, None, None),
]


def _connect(database: str):
    cfg = _env.mysql_root_config()
    return pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=database,
        charset="utf8mb4",
        autocommit=False,
    )


def seed_target(env_name: str, topology: dict[str, dict[str, str]]) -> tuple[int, int]:
    slot = "name" if env_name == "dev" else "test_name"
    intel_db = topology["intel"][slot]
    control_db = topology["control"][slot]

    conn = _connect(intel_db)
    try:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO tenants (tenant_id, name, status, created_at) VALUES (%s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE name=VALUES(name), status=VALUES(status)",
                TENANTS,
            )
            cur.executemany(
                "INSERT INTO environments (env_id, tenant_id, code, name, created_at) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE tenant_id=VALUES(tenant_id), code=VALUES(code), name=VALUES(name)",
                ENVIRONMENTS,
            )
            users: dict[str, tuple[str, str, str, str]] = {}
            grants = []
            for user_id, tenant_id, display_name, role_code, shop_id, warehouse_id, customer_id in USER_GRANTS:
                users.setdefault(user_id, (user_id, tenant_id, display_name, "ACTIVE", FIXED_AT))
                grants.append((
                    f"GR-{user_id}-{role_code}",
                    tenant_id,
                    user_id,
                    role_code,
                    shop_id,
                    warehouse_id,
                    customer_id,
                    FIXED_AT,
                ))
            cur.executemany(
                "INSERT INTO users (user_id, tenant_id, display_name, status, created_at) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE tenant_id=VALUES(tenant_id), display_name=VALUES(display_name), "
                "status=VALUES(status)",
                list(users.values()),
            )
            cur.executemany(
                "INSERT INTO user_grants (grant_id, tenant_id, user_id, role_code, shop_id, warehouse_id, "
                "customer_id, granted_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE tenant_id=VALUES(tenant_id), user_id=VALUES(user_id), "
                "role_code=VALUES(role_code), shop_id=VALUES(shop_id), warehouse_id=VALUES(warehouse_id), "
                "customer_id=VALUES(customer_id), granted_at=VALUES(granted_at)",
                grants,
            )
            # M18 demo credentials (username = lowercase user_id, default password asa-demo-pass).
            from app.identity.auth import DEMO_CREDENTIAL_USERS, DEMO_PASSWORD, hash_password

            _env.load_env()
            demo_password = os.environ.get("ASA_DEMO_PASSWORD") or DEMO_PASSWORD
            cur.execute("SELECT username FROM auth_credentials")
            existing_usernames = {row[0] for row in cur.fetchall()}
            user_tenants = {item[0]: item[1] for item in USER_GRANTS}
            for demo_user in DEMO_CREDENTIAL_USERS:
                username = demo_user.lower()
                if username in existing_usernames:
                    continue
                cur.execute(
                    "INSERT INTO auth_credentials (credential_id, tenant_id, user_id, username, "
                    " password_hash, status, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,'ACTIVE',%s,%s)",
                    (
                        f"CRED-{demo_user}", user_tenants[demo_user], demo_user, username,
                        hash_password(demo_password), FIXED_AT, FIXED_AT,
                    ),
                )

            cur.execute(f"SELECT COUNT(*) FROM `{intel_db}`.tenants WHERE tenant_id IN ('TNT-000001','TNT-000002')")
            tenant_count = cur.fetchone()[0]
            cur.execute(f"SELECT COUNT(*) FROM `{intel_db}`.users")
            user_count = cur.fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    conn = _connect(control_db)
    try:
        with conn.cursor() as cur:
            for key, value in (
                ("seed", SEED),
                ("as_of_frozen", AS_OF),
                ("fixtures_version", "v0.3-m0"),
            ):
                cur.execute(
                    f"INSERT INTO `{control_db}`.meta (meta_key, meta_value) VALUES (%s, %s) "
                    "ON DUPLICATE KEY UPDATE meta_value=VALUES(meta_value)",
                    (key, value),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return tenant_count, user_count


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed deterministic two-tenant M0 fixtures")
    parser.add_argument("--env", choices=["all", "dev", "test"], default="all")
    args = parser.parse_args()
    topology = _env.schema_topology()
    envs = ["dev", "test"] if args.env == "all" else [args.env]
    for env_name in envs:
        tenant_count, user_count = seed_target(env_name, topology)
        print(f"seed fixtures {env_name}: tenants={tenant_count} users={user_count} grants={len(USER_GRANTS)}")
    print("SEED FIXTURES OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())