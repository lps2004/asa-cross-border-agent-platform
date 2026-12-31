# -*- coding: utf-8 -*-
"""M0-T1: four-schema migration & account isolation checks against local asa-mysql."""
from __future__ import annotations

import pymysql
import pytest

from tests.conftest import connect_root, connect_user

EXPECTED_COUNTS = {
    "control": (21, 0, 8),
    "supply": (19, 0, 12),
    "trade": (12, 1, 6),
    "intel": (43, 0, 3),
}


def _names(topology: dict) -> dict[str, tuple[str, str]]:
    return {
        key: (cfg["name"], cfg["test_name"])
        for key, cfg in topology.items()
    }


@pytest.mark.integration
@pytest.mark.parametrize("env_slot", [0, 1], ids=["main", "test"])
@pytest.mark.parametrize("schema_key", ["control", "supply", "trade", "intel"])
def test_schema_object_counts(root_db, topology, schema_key, env_slot):
    db_name = _names(topology)[schema_key][env_slot]
    with root_db.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema=%s AND table_type='BASE TABLE'",
            (db_name,),
        )
        tables = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.views WHERE table_schema=%s",
            (db_name,),
        )
        views = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema=%s",
            (db_name,),
        )
        triggers = cur.fetchone()[0]
    assert (tables, views, triggers) == EXPECTED_COUNTS[schema_key], (
        db_name,
        (tables, views, triggers),
    )


@pytest.mark.integration
@pytest.mark.parametrize("env_slot", [0, 1], ids=["main", "test"])
def test_migration_versions_recorded(root_db, topology, env_slot):
    names = _names(topology)
    expected = {"control": [1, 2, 3, 4], "supply": [1, 2, 3], "trade": [1]}
    for key, versions in expected.items():
        db_name = names[key][env_slot]
        with root_db.cursor() as cur:
            cur.execute(f"SELECT version FROM `{db_name}`.schema_migrations ORDER BY version")
            got = [row[0] for row in cur.fetchall()]
        assert got == versions, (db_name, got)

    control_db = names["control"][env_slot]
    with root_db.cursor() as cur:
        cur.execute(
            f"SELECT meta_value FROM `{control_db}`.meta WHERE meta_key=%s",
            ("migration:intel:0001:0001_init",),
        )
        assert cur.fetchone() is not None
        cur.execute(
            f"SELECT meta_value FROM `{control_db}`.meta WHERE meta_key=%s",
            ("migration:intel:0003:0003_auth",),
        )
        assert cur.fetchone() is not None


@pytest.mark.integration
@pytest.mark.parametrize("env_slot", [0, 1], ids=["main", "test"])
def test_v03_control_check_constraints(root_db, topology, env_slot):
    control_db = _names(topology)["control"][env_slot]
    names = ("ck_changes_domain", "ck_changes_action", "ck_changes_amt", "ck_tasks_kind")
    with root_db.cursor() as cur:
        cur.execute(
            "SELECT CONSTRAINT_NAME, CHECK_CLAUSE FROM information_schema.CHECK_CONSTRAINTS "
            "WHERE CONSTRAINT_SCHEMA=%s AND CONSTRAINT_NAME IN (%s,%s,%s,%s)",
            (control_db, *names),
        )
        rows = dict(cur.fetchall())
    assert set(rows) == set(names), rows
    assert "crm" in rows["ck_changes_domain"]
    assert "internal_ticket" in rows["ck_changes_action"]
    assert "internal_ticket" in rows["ck_changes_amt"]
    assert "internal_ticket" in rows["ck_tasks_kind"]


@pytest.mark.integration
def test_accounts_least_privilege_isolation(topology):
    for key, cfg in topology.items():
        for db in (cfg["name"], cfg["test_name"]):
            conn = connect_user(cfg["user"], cfg["password"], db)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    assert cur.fetchone()[0] == 1
            finally:
                conn.close()

    cross_checks = [
        ("control", "supply"),
        ("control", "trade"),
        ("control", "intel"),
        ("supply", "control"),
        ("trade", "control"),
        ("intel", "control"),
        ("intel", "supply"),
        ("intel", "trade"),
    ]
    for account_schema, forbidden_schema in cross_checks:
        cfg = topology[account_schema]
        forbidden_db = topology[forbidden_schema]["name"]
        with pytest.raises(pymysql.err.OperationalError) as exc_info:
            conn = connect_user(cfg["user"], cfg["password"], forbidden_db)
            conn.close()
        assert exc_info.value.args[0] in (1044, 1045), (cfg["user"], forbidden_db, exc_info.value)


@pytest.mark.integration
def test_intel_audit_append_only_trigger_on_test_db(topology, root_db):
    db = topology["intel"]["test_name"]
    conn = connect_root(db)
    conn.autocommit(False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_log (at, actor, role_code, action, target, detail_json, trace_id) "
                "VALUES ('2026-12-28 12:00:00.000','U-TEST','ADMIN','bootstrap.smoke','smoke','{}','trace-smoke')"
            )
            with pytest.raises(pymysql.err.OperationalError) as exc_info:
                cur.execute("UPDATE audit_log SET action='tamper' WHERE actor='U-TEST'")
            assert "INTEL_AUDIT_APPEND_ONLY" in str(exc_info.value)
        conn.rollback()
    finally:
        conn.close()


@pytest.mark.integration
def test_bootstrap_script_is_idempotent():
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "bootstrap_db.py")],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.count("already applied") >= 10, proc.stdout