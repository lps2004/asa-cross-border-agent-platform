# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

import pymysql
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import _env  # noqa: E402


def connect_root(database: str | None = None):
    kw = _env.mysql_root_config()
    if database:
        kw["database"] = database
    return pymysql.connect(autocommit=True, **kw)


def connect_user(user: str, password: str, database: str | None = None):
    kw = _env.mysql_root_config()
    return pymysql.connect(
        host=kw["host"],
        port=kw["port"],
        user=user,
        password=password,
        charset="utf8mb4",
        database=database,
        autocommit=True,
        connect_timeout=5,
    )


@pytest.fixture(scope="session")
def topology() -> dict[str, dict[str, str]]:
    return _env.schema_topology()


@pytest.fixture(scope="session")
def root_db():
    conn = connect_root()
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def m1_db(topology):
    """Clean asa_intel_test M1 tables before/after each M1 integration test."""
    from tests.m1_support import clean_intel_m1

    db = topology["intel"]["test_name"]
    clean_intel_m1(db)
    try:
        yield db
    finally:
        clean_intel_m1(db)


@pytest.fixture()
def m5_db(topology):
    """Clean asa_intel_test M1 + M2 + M5 tables before/after each M5 test."""
    from tests.m5_support import clean_intel_m5

    db = topology["intel"]["test_name"]
    clean_intel_m5(db)
    try:
        yield db
    finally:
        clean_intel_m5(db)


@pytest.fixture()
def m2_db(topology):
    """Clean asa_intel_test M1 + M2 tables before/after each M2 integration test."""
    from tests.m2_support import clean_intel_m2

    db = topology["intel"]["test_name"]
    clean_intel_m2(db)
    try:
        yield db
    finally:
        clean_intel_m2(db)


@pytest.fixture()
def m3_db(topology):
    """Clean asa_intel_test M1–M3 tables and seed M3 fixtures before/after each test."""
    from scripts.seed_m3 import seed_m3_database
    from tests.m3_support import clean_intel_m3

    db = topology["intel"]["test_name"]
    clean_intel_m3(db)
    seed_m3_database(db)
    try:
        yield db
    finally:
        clean_intel_m3(db)


@pytest.fixture()
def m3_control(topology):
    """Clean asa_control_test M3 control rows before/after each test."""
    from tests.m3_support import clean_control_m3

    db = topology["control"]["test_name"]
    clean_control_m3(db)
    try:
        yield db
    finally:
        clean_control_m3(db)


@pytest.fixture()
def m4_env(topology, tmp_path):
    """Isolated M4 test env: pristine supply/trade test DBs + clean control DB + tmp CRM store."""
    from tests.m4_support import clean_control_m4, reset_supply_trade_test

    control_db = topology["control"]["test_name"]
    reset_supply_trade_test(topology)
    clean_control_m4(control_db)
    try:
        yield {
            "control_db": control_db,
            "supply_db": topology["supply"]["test_name"],
            "trade_db": topology["trade"]["test_name"],
            "crm_path": tmp_path / "crm_sandbox.sqlite3",
            "topology": topology,
        }
    finally:
        clean_control_m4(control_db)
        reset_supply_trade_test(topology)