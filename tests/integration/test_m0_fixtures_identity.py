# -*- coding: utf-8 -*-
"""M0-T2: two-tenant fixtures + identity/role/scope minimum implementation."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.domain.enums import PlatformRole
from app.identity.service import IdentityService
from tests.conftest import connect_root

ROOT = Path(__file__).resolve().parents[2]


def _run_seed_fixtures(env: str = "test") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "seed_fixtures.py"), "--env", env],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


@pytest.fixture(scope="module")
def seeded_identity(topology):
    first = _run_seed_fixtures("test")
    assert first.returncode == 0, first.stdout + first.stderr
    second = _run_seed_fixtures("test")
    assert second.returncode == 0, second.stdout + second.stderr
    return IdentityService(database=topology["intel"]["test_name"])


@pytest.mark.integration
def test_fixtures_are_idempotent_and_complete(topology, seeded_identity):
    intel_db = topology["intel"]["test_name"]
    control_db = topology["control"]["test_name"]
    conn = connect_root(intel_db)
    try:
        with conn.cursor() as cur:
            for tenant_id in ("TNT-000001", "TNT-000002"):
                cur.execute("SELECT COUNT(*) FROM tenants WHERE tenant_id=%s", (tenant_id,))
                assert cur.fetchone()[0] == 1
            cur.execute("SELECT COUNT(*) FROM tenants WHERE tenant_id IN ('TNT-000001','TNT-000002')")
            assert cur.fetchone()[0] == 2
            cur.execute(
                "SELECT COUNT(*) FROM environments WHERE tenant_id IN ('TNT-000001','TNT-000002')"
            )
            assert cur.fetchone()[0] == 4
            cur.execute("SELECT COUNT(*) FROM users WHERE user_id LIKE 'U-%' OR user_id LIKE 'A-%'")
            assert cur.fetchone()[0] == 19
            cur.execute(
                "SELECT COUNT(DISTINCT role_code) FROM user_grants "
                "WHERE tenant_id='TNT-000001'"
            )
            assert cur.fetchone()[0] == 9
            cur.execute(
                "SELECT COUNT(DISTINCT role_code) FROM user_grants "
                "WHERE tenant_id='TNT-000002'"
            )
            assert cur.fetchone()[0] == 9

        # control meta frozen values
        conn2 = connect_root(control_db)
        try:
            with conn2.cursor() as cur:
                cur.execute("SELECT meta_key, meta_value FROM meta")
                meta = dict(cur.fetchall())
            assert meta["seed"] == "20261228"
            assert meta["as_of_frozen"] == "2026-12-28T12:00:00+08:00"
        finally:
            conn2.close()
    finally:
        conn.close()


@pytest.mark.integration
def test_identity_load_and_cross_tenant_isolation(seeded_identity):
    p = seeded_identity.load_principal("TNT-000001", "U-2001")
    assert p is not None
    assert p.tenant_id == "TNT-000001"
    assert p.user_id == "U-2001"
    assert p.has_role(PlatformRole.BUYER)
    assert not p.has_role(PlatformRole.MANAGER)

    # Same user_id must not resolve under another tenant (cross-tenant isolation).
    assert seeded_identity.load_principal("TNT-000002", "U-2001") is None
    # Unknown user -> None.
    assert seeded_identity.load_principal("TNT-000001", "U-9999") is None


@pytest.mark.integration
def test_role_and_scope_checks(seeded_identity):
    buyer = seeded_identity.load_principal("TNT-000001", "U-2001")
    assert buyer is not None
    assert seeded_identity.can(buyer, PlatformRole.BUYER)
    assert seeded_identity.can(buyer, PlatformRole.BUYER, warehouse_id="WH-US-01")
    assert not seeded_identity.can(buyer, PlatformRole.BUYER, warehouse_id="WH-DE-01")
    assert not seeded_identity.can(buyer, PlatformRole.BUYER, tenant_id="TNT-000002")
    assert not seeded_identity.can(buyer, PlatformRole.MANAGER)

    with pytest.raises(Exception) as exc_info:
        seeded_identity.require(buyer, PlatformRole.BUYER, warehouse_id="WH-DE-01")
    assert getattr(exc_info.value, "code", None) == "FORBIDDEN"

    support = seeded_identity.load_principal("TNT-000001", "U-2002")
    assert support is not None
    assert seeded_identity.can(support, PlatformRole.SUPPORT, customer_id="CUST-001")
    assert not seeded_identity.can(support, PlatformRole.SUPPORT, customer_id="CUST-002")

    analyst = seeded_identity.load_principal("TNT-000001", "U-1003")
    assert analyst is not None
    assert seeded_identity.can(analyst, PlatformRole.ANALYST, shop_id="SHOP-US-01")
    assert not seeded_identity.can(analyst, PlatformRole.ANALYST, shop_id="SHOP-DE-01")


@pytest.mark.integration
def test_admin_does_not_implicitly_get_approval_or_execution(seeded_identity):
    admin = seeded_identity.load_principal("TNT-000001", "U-1001")
    assert admin is not None
    assert seeded_identity.can(admin, PlatformRole.ADMIN)
    assert not seeded_identity.can(admin, PlatformRole.MANAGER)
    assert not seeded_identity.can(admin, PlatformRole.EXECUTOR)
    assert not seeded_identity.can(admin, PlatformRole.BUYER)


@pytest.mark.integration
def test_manager_and_second_tenant_principal(seeded_identity):
    manager = seeded_identity.load_principal("TNT-000001", "A-01")
    assert manager is not None
    assert seeded_identity.can(manager, PlatformRole.MANAGER)
    assert not seeded_identity.can(manager, PlatformRole.EXECUTOR)

    tenant2_buyer = seeded_identity.load_principal("TNT-000002", "U-3004")
    assert tenant2_buyer is not None
    assert tenant2_buyer.tenant_id == "TNT-000002"
    assert seeded_identity.can(tenant2_buyer, PlatformRole.BUYER, warehouse_id="WH-DE-01")
    assert not seeded_identity.can(tenant2_buyer, PlatformRole.BUYER, warehouse_id="WH-US-01")
    assert not seeded_identity.can(tenant2_buyer, PlatformRole.BUYER, tenant_id="TNT-000001")